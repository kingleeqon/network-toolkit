# -*- coding: utf-8 -*-
"""连接层：双通道 netmiko / paramiko（+ telnetlib）（对应 PRD FR-130）。

对上层暴露统一 Session 接口：send(cmd) / disconnect()。
工具不得感知底层通道差异；通道由 vendor_profiles.json 的 driver 决定，默认 netmiko。
第三方库均为可选依赖，缺失时抛 DependencyMissing（由异常映射归类）。
"""
import logging
import os
import re
import socket
import time
from typing import Optional

from core.errors import DependencyMissing
from infra.vendor_profiles import get_e1000_sequence, get_profile

logger = logging.getLogger(__name__)

# 提示符判定：行尾是 # / > / ]（与现场脚本 PROMPT_RE 一致）
_PROMPT_RE = re.compile(r"[\#\>\]]\s*$")


class Session(object):
    """统一会话接口。"""

    def send(self, cmd, timeout=30, end_marker=None):
        """执行一条命令并返回完整回显。

        end_marker：可选的结束标记（如烽火配置的 !end）。给了就以它为准，
        没有才回退到「提示符 + 空闲」判定。
        """
        raise NotImplementedError

    def send_timing(self, cmd, timeout=10):
        """敲一条命令、不等完整回显。

        E1000 那种"进 vty 改屏显"的场景要用：那些命令没有可识别的结束标志，
        用 send_command 会一直等到超时。
        """
        return self.send(cmd, timeout=timeout)

    def disconnect(self):
        raise NotImplementedError

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.disconnect()
        return False


def _decode(data):
    from core.textio import decode_bytes
    return decode_bytes(data)


def host_key_policy_name():
    """SSH host key 策略（S11）：环境变量 NETWORK_TOOLKIT_HOST_KEY_POLICY。

    - tofu（默认）：首次连接记录指纹到 app 数据目录 known_hosts，
      之后密钥变更直接拒绝（防中间人/设备被替换）。首次连接行为与
      以前 AutoAdd 一致，不破坏现场用法。
    - strict：只接受 known_hosts 里已有的主机，未知直接拒绝。
    - auto：旧行为，无条件信任（不推荐，仅排障时临时用）。
    """
    name = os.environ.get("NETWORK_TOOLKIT_HOST_KEY_POLICY", "tofu").strip().lower()
    return name if name in ("tofu", "strict", "auto") else "tofu"


def _known_hosts_path():
    from core.result_writer import app_data_dir
    return app_data_dir() / "known_hosts"


def _apply_host_key_policy(client, paramiko):
    policy = host_key_policy_name()
    if policy == "auto":
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        return policy
    path = _known_hosts_path()
    try:
        if path.is_file():
            client.load_host_keys(str(path))
    except Exception as exc:
        logger.warning("known_hosts 读取失败（%s）：%s", path, exc)
    if policy == "strict":
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
    else:  # tofu：未知主机记录、已记录主机密钥变更由 paramiko 拒绝
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    return policy


def _save_host_keys(client):
    if host_key_policy_name() != "tofu":
        return
    try:
        path = _known_hosts_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        client.save_host_keys(str(path))
    except Exception as exc:
        logger.warning("known_hosts 保存失败：%s", exc)


class NetmikoSession(Session):
    """通道 A：netmiko，自动处理分页与 enable。"""

    def __init__(self, device, credential, device_type, timeout=30, paging_cmd=""):
        try:
            from netmiko import ConnectHandler
        except ImportError:
            raise DependencyMissing("未安装 netmiko，请执行 pip install 'netmiko>=4.1,<5.0'")
        self.device = device
        timeout = int(timeout or 30)
        kwargs = {
            "device_type": device_type or "autodetect",
            "host": device.ip,
            "username": credential.username,
            "password": credential.secret,
            # 连接超时/读超时分开给：现场脚本用的是 conn_timeout=60、
            # read_timeout_override=120，命令输出慢时按工具的超时值读会截断
            "timeout": timeout,
            "conn_timeout": min(timeout, 60),
            "read_timeout_override": max(timeout, 120),
            "session_timeout": timeout * 3,
            "fast_cli": False,
        }
        if device.port:
            kwargs["port"] = device.port
        if getattr(credential, "enable", ""):
            kwargs["secret"] = credential.enable
        self.conn = ConnectHandler(**kwargs)
        # 登录后先关分屏，否则长输出会被 --More-- 截断
        if paging_cmd:
            try:
                self.conn.send_command_timing(paging_cmd)
            except Exception:
                pass

    def send(self, cmd, timeout=30, end_marker=None):
        return self.conn.send_command(cmd, read_timeout=timeout)

    def send_timing(self, cmd, timeout=10):
        try:
            return self.conn.send_command_timing(cmd)
        except Exception:
            return ""

    def disconnect(self):
        try:
            self.conn.disconnect()
        except Exception as exc:
            logger.debug("netmiko 断开异常（忽略）：%s", exc)


class ParamikoSession(Session):
    """通道 B：paramiko 原生，自行处理分页与提示符。

    读回显的判定方式对齐现场脚本 netmiko_SSH_device_system.py：
    分页提示 → 回空格继续；命中结束标记（烽火配置的 !end）→ 收工；
    最后一行是提示符且之后 0.6 秒没有新数据 → 收工。
    """

    IDLE_WAIT = 0.6        # 见到提示符后再等这么久，确认后面没有数据
    PAGER_IDLE_WAIT = 1.0  # 分页场景：静默这么久就回空格翻页
    POLL_INTERVAL = 0.15   # 轮询间隔
    MAX_PAGES = 200        # 最多翻多少页（防死循环）
    DEFAULT_PAGING = ("--More--", "--More --", "---- More ----", "More", "more",
                      "press q to stop", "按回车继续", "回车继续")

    def __init__(self, device, credential, timeout=30, paging="", paging_off=""):
        try:
            import paramiko
        except ImportError:
            raise DependencyMissing("未安装 paramiko，请执行 pip install 'paramiko>=3.0,<4.0'")
        self.paging = paging
        self.client = paramiko.SSHClient()
        _apply_host_key_policy(self.client, paramiko)
        self.client.connect(
            hostname=device.ip,
            port=device.port or 22,
            username=credential.username,
            password=credential.secret,
            timeout=timeout,
            look_for_keys=False,
            allow_agent=False,
        )
        _save_host_keys(self.client)
        self.shell = self.client.invoke_shell()
        self.shell.settimeout(timeout)
        time.sleep(0.3)
        self._drain()
        # 迪普/烽火等需先发送分页关闭命令；回显必须等到静默，
        # 否则它的残留会被下一条命令当成回显读走
        if paging_off:
            try:
                self.shell.send(paging_off + "\n")
                time.sleep(0.3)
                self._drain_until_idle()
            except Exception:
                pass

    def _drain(self):
        try:
            data = b""
            while self.shell.recv_ready():
                data += self.shell.recv(65535)
            return _decode(data)
        except socket.timeout:
            return ""

    def _drain_until_idle(self, idle=0.8, max_wait=6.0):
        """丢弃通道里已有/将有的数据，直到静默一段时间。

        用于登录后和关分屏命令之后：不清干净的话，残留回显会被下一条
        命令读走（表现为「配置备份文件里是接口信息」）。
        """
        deadline = time.time() + max_wait
        last_data = time.time()
        while time.time() < deadline:
            if self.shell.recv_ready():
                try:
                    self.shell.recv(65535)
                except Exception:
                    break
                last_data = time.time()
            else:
                if time.time() - last_data >= idle:
                    break
                time.sleep(self.POLL_INTERVAL)

    def _is_paging(self, text):
        """最后一行是不是分页提示（--More-- 之类）。"""
        tail = text[-300:]
        if not tail.strip():
            return False
        last = tail.rstrip().splitlines()[-1].strip()
        if last in self.DEFAULT_PAGING:
            return True
        return bool(self.paging) and last.endswith(self.paging)

    def send(self, cmd, timeout=30, end_marker=None):
        # 先清掉上一条命令的残留，否则会被当成本条命令的回显
        self._drain_until_idle(idle=0.3, max_wait=1.5)
        self.shell.send(cmd + "\n")
        return self._read(timeout, end_marker=end_marker)

    def send_timing(self, cmd, timeout=10):
        """敲一条命令后短暂读一下，不等提示符。"""
        try:
            self.shell.send(cmd + "\n")
            time.sleep(0.5)
            return self._drain()
        except Exception:
            return ""

    def _read(self, timeout=30, end_marker=None):
        """读一条命令的输出。

        有 end_marker（烽火交换机的配置以 !end 收尾）：只有拿到标记才算
        读完；中途分页就回空格翻页；长时间没数据也回空格试翻页，设备的分页
        提示形态不固定，认不出时靠翻页兜底，否则只能拿到第一屏（配置残缺）。

        没有 end_marker：末行是提示符且静默 IDLE_WAIT 即收工。
        """
        buffer = b""
        deadline = time.time() + timeout
        idle_until = None
        prompt_seen = False
        pages = 0
        complete = False
        closed = False
        while time.time() < deadline:
            try:
                if not self.shell.recv_ready():
                    # 暂时没数据
                    if idle_until is None or time.time() < idle_until:
                        time.sleep(self.POLL_INTERVAL)
                        continue
                    # 静默已超时
                    if end_marker and pages < self.MAX_PAGES:
                        # 还没拿到结束标记：回空格翻页继续读
                        self.shell.send(" ")
                        pages += 1
                        idle_until = None
                        time.sleep(0.2)
                        continue
                    complete = prompt_seen and not end_marker
                    break

                chunk = self.shell.recv(65535)
                if not chunk:
                    closed = True
                    break
                buffer += chunk
                text = _decode(buffer)

                # 结束标记（烽火配置以 !end 收尾）：命中即算读全
                if end_marker and end_marker in text:
                    complete = True
                    break

                # 分页提示：回一个空格继续读
                if self._is_paging(text):
                    self.shell.send(" ")
                    pages += 1
                    idle_until = None
                    time.sleep(0.2)
                    continue

                lines = text.rstrip().splitlines()
                last = lines[-1] if lines else ""
                if _PROMPT_RE.search(last):
                    prompt_seen = True
                if end_marker or prompt_seen:
                    idle_until = time.time() + (self.IDLE_WAIT if prompt_seen
                                                else self.PAGER_IDLE_WAIT)
            except socket.timeout:
                if not self.shell.recv_ready():
                    break
            except Exception as exc:
                # 读一半通道异常：半截回显不能当成功返回（S11）
                raise ConnectionError(
                    "读取设备回显时通道异常，已收到 %d 字节（不完整）：%s"
                    % (len(buffer), exc))
            time.sleep(self.POLL_INTERVAL)
        self.last_read_complete = complete
        if end_marker and not complete:
            # 指定了结束标记却没读到 = 配置确定不完整，明确失败
            # 而不是把半截配置当成功落盘
            raise TimeoutError(
                "未读到结束标记 %s（已收到 %d 字节），回显不完整"
                % (end_marker, len(buffer)))
        if closed and not prompt_seen and buffer:
            raise ConnectionError(
                "设备在回显完整前断开连接（已收到 %d 字节）" % len(buffer))
        if not complete and buffer:
            logger.warning("回显可能不完整（未见提示符收尾，%d 字节）",
                           len(buffer))
        return _decode(buffer)

    def disconnect(self):
        try:
            self.client.close()
        except Exception as exc:
            logger.debug("paramiko 断开异常（忽略）：%s", exc)


class TelnetSession(Session):
    """Telnet 通道（标准库 telnetlib；Python 3.13 起移除，需 telnetlib3）。"""

    IDLE_WAIT = 0.8

    def __init__(self, device, credential, timeout=30, paging=""):
        try:
            import telnetlib
        except ImportError:
            raise DependencyMissing("当前 Python 版本已移除 telnetlib，请安装 telnetlib3 后适配")
        self.paging = paging
        self.tn = telnetlib.Telnet(device.ip, device.port or 23, timeout=timeout)
        self._expect_login(credential, timeout)

    @staticmethod
    def _encode(text):
        # Telnet 老设备按 GBK 字节走；纯 ASCII 时与 ascii 编码一致。
        # 以前 encode("ascii") 遇到中文用户名/密码直接崩。
        return str(text or "").encode("gb18030", errors="replace")

    def _expect_login(self, credential, timeout):
        from core.errors import CredentialError
        self.tn.read_until(b"ogin: ", timeout=timeout)
        self.tn.write(self._encode(credential.username) + b"\n")
        if credential.secret:
            self.tn.read_until(b"assword: ", timeout=timeout)
            self.tn.write(self._encode(credential.secret) + b"\n")
        time.sleep(0.3)
        # 登录结果要验：以前密码错也当登录成功，后续命令回显全是登录提示
        try:
            data = self.tn.read_very_eager()
        except Exception:
            data = b""
        text = _decode(data).lower()
        if any(w in text for w in ("login incorrect", "authentication failed",
                                   "access denied", "登录失败", "密码错误")):
            raise CredentialError("Telnet 登录失败（用户名或密码错误）")
        self._login_banner = _decode(data)

    def send(self, cmd, timeout=30, end_marker=None):
        """读到结束标记/提示符行尾/静默为止；分页提示反复回空格。

        以前 read_until(b"#") 在输出里第一个 # 就停（接口描述含 # 必截断），
        且分页只处理一次。
        """
        self.tn.write(self._encode(cmd) + b"\n")
        buffer = b""
        deadline = time.time() + timeout
        last_data = time.time()
        while time.time() < deadline:
            try:
                chunk = self.tn.read_very_eager()
            except EOFError:
                break
            if chunk:
                buffer += chunk
                last_data = time.time()
                text = _decode(buffer)
                if end_marker and end_marker in text:
                    break
                tail = text[-300:]
                if self.paging and tail.rstrip().endswith(self.paging):
                    self.tn.write(b" ")
                    continue
                lines = text.rstrip().splitlines()
                if lines and _PROMPT_RE.search(lines[-1]) \
                        and time.time() - last_data >= 0:
                    # 见提示符后等一小段静默确认没有后续数据
                    time.sleep(0.2)
                    more = self.tn.read_very_eager()
                    if not more:
                        break
                    buffer += more
                    last_data = time.time()
            else:
                if buffer and time.time() - last_data >= self.IDLE_WAIT:
                    break
                time.sleep(0.1)
        text = _decode(buffer)
        if end_marker and end_marker not in text:
            raise TimeoutError(
                "Telnet 未读到结束标记 %s（已收到 %d 字节），回显不完整"
                % (end_marker, len(buffer)))
        return text

    def disconnect(self):
        try:
            self.tn.close()
        except Exception as exc:
            logger.debug("telnet 断开异常（忽略）：%s", exc)


def open_session(device, timeout=30, ctx=None, paging_cmd=None):
    """按厂商配置选择通道，返回统一 Session（上下文管理器）。

    用法：with ctx.open_session(dev, 30) as s: text = s.send(cmd)

    paging_cmd：登录后要发的"关闭分屏"命令（各厂商不同，调用方按场景算好传进来；
    为空则按厂商配置里的默认值）。
    """
    from core.errors import CredentialError
    from infra.credential_store import get_credential

    profile, matched = get_profile(device.vendor)
    if not matched and ctx is not None:
        ctx.log("未识别厂商「%s」，使用通用命令，结果可能不完整" % (device.vendor or "空"),
                level="WARN", ip=device.ip)

    # 账号密码来源：清单里直接带的 > 凭证库引用（两者都支持）
    if getattr(device, "username", "") or getattr(device, "password", ""):
        from infra.credential_store import Credential
        credential = Credential(name=device.credential_ref or "设备清单",
                                username=device.username,
                                secret=device.password,
                                enable=getattr(device, "enable_password", "") or "")
    else:
        credential = get_credential(device.credential_ref)
        if credential is None:
            raise CredentialError(
                "设备清单里没有用户名/密码，凭证库也没有「%s」"
                % (device.credential_ref or "（未指定）"))

    protocol = (device.protocol or "ssh").lower()
    if protocol == "telnet":
        return TelnetSession(device, credential, timeout=timeout, paging=profile.get("paging", ""))

    if paging_cmd is None:
        from infra.vendor_profiles import get_paging_cmd
        paging_cmd = get_paging_cmd(device.vendor, device.ip, device.hostname)

    driver = (profile.get("driver") or "netmiko").lower()
    if driver == "netmiko":
        return NetmikoSession(device, credential,
                              device_type=profile.get("netmiko_device_type", "autodetect"),
                              timeout=timeout, paging_cmd=paging_cmd)
    return ParamikoSession(device, credential, timeout=timeout,
                           paging=profile.get("paging", ""),
                           paging_off=paging_cmd)


def run_e1000(session, cmd, timeout=30):
    """华为 E1000 的特殊采集：进 vty 关屏显 → 执行命令 → 还原并退出视图。

    这类设备的 `screen-length 0 temporary` 不生效，必须进 vty 改；
    序列里的命令都不带可识别结束标志，所以用 send_timing（不等提示符）。

    命令必须夹在 undo screen-length 之前：undo 之后分页立刻恢复，
    长输出会卡在 ---- More ---- 上等不到提示符（表现为 Pattern not detected）。
    exit 必须 return：只 undo 不退出的话会话停在 [xxx-ui-vty0-4]，
    同一个会话里后续命令按基准提示符判定都会失败。

    现场脚本参考：netmiko_SSH_device_system.py / netmiko_SSH.py 的
    execute_commands_e1000。
    """
    enter, leave = get_e1000_sequence()
    for c in enter:
        try:
            session.send_timing(c, timeout=min(timeout, 15))
        except Exception:
            pass
    out = ""
    try:
        out = session.send(cmd, timeout=timeout)
    finally:
        for c in leave:
            try:
                session.send_timing(c, timeout=min(timeout, 15))
            except Exception:
                pass
    return out
