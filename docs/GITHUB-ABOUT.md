# GitHub 仓库门面文案（粘贴用）

> 这份文件是给仓库维护者照着填 GitHub 设置用的，不影响程序运行。

## About 描述（仓库主页右侧齿轮里填，二选一）

中文版（推荐，受众以国内运维为主）：

```
把零散运维脚本变成可视化工具箱：14 个工具覆盖 CRC 对比/趋势、批量 Ping、配置备份、接口采集，支持华为/华三/中兴/思科等 7 家厂商，插件式接入、DPAPI 凭证加密、Windows 真机 CI。Python 3.8 + Rust 双 UI。
```

英文版：

```
Visual toolbox for network operations: 14 plugin tools for CRC comparison/trend, batch ping, config backup and interface collection across 7 vendors (Huawei, H3C, ZTE, Cisco...). DPAPI credential encryption, dual Python/Rust UI, real-Windows CI.
```

## Website

暂时留空；以后发了 Release 或文档站再填。不要填无关链接。

## Topics（最多 20 个，照抄）

```
network-automation
network-operations
network-monitoring
crc
ping
netmiko
paramiko
windows
python
tkinter
rust
egui
devops
network-tools
switch
snmp
securecrt
ops-toolbox
```

## Social preview（分享到微信/推特时显示的大图）

仓库 **Settings → General → Social preview → Upload an image**，上传 `docs/images/banner.png`（1280×640，正好是官方推荐尺寸）。

## 其他涨 Star 小动作

- **置顶仓库**：个人主页 Customize your pins，把本仓库置顶。
- **发 Release**：已配自动编译发版（`.github/workflows/release.yml`），打标签即自动在 Windows 真机编译 Rust 界面、打包 zip 并发布 Release，不用手动编译：

  ```bash
  git tag v0.1.0
  git push origin v0.1.0
  ```

  也可以在 Actions 页面手动触发该 workflow，只编译打包上传 artifact 验证、不发 Release。
- **License**：已选 MIT 并添加 LICENSE 文件，README 徽章已同步。


## v0.1.0 Release 发布说明（自动发版已带简短说明，想写详细版时发布后编辑 Release 粘贴下面内容）

标题：`v0.1.0 · 网络运维工具箱首个公开版本`

```markdown
## 网络运维工具箱 v0.1.0

把零散运维脚本整合为可视化工具箱：新脚本按契约包装后自动出现在界面上，不用改主程序。

### 亮点
- 14 个插件工具：CRC 对比/趋势分析、批量 Ping、配置备份、接口采集、IP 提取/计算、SecureCRT 会话管理、中兴合规检查等
- 支持华为 / 华三 / 中兴 / 思科 / 烽火 / 迪普 / 锐捷 7 家厂商，netmiko + paramiko 双通道自动切换
- 凭证用 Windows DPAPI 加密存储，工具只拿引用不碰明文
- 仪表盘风格图表：CRC 排行前三名突出、趋势/持续恶化分析、Ping 延迟与丢包可视化，CLI 可导出 PNG
- 应用内调度 + Windows 计划任务双套定时；Python 与 Rust 双 UI
- 每次提交在真实 Windows + Python 3.8 环境跑 CI（170 个测试 + 冒烟）

### 安装
需要 Windows + Python 3.8.10：
​```bash
git clone https://github.com/kingleeqon/network-toolkit.git
cd network-toolkit
pip install -r requirements.txt
python main.py --selftest   # 自检
python main.py              # 启动 GUI
​```

### 已知限制
- 目标环境为 Windows + Python 3.8，其他平台/版本未做适配保证
- SecureCRT 会话改名/同步两个工具仍在开发中（标 🚧），请先在副本上验证再用于正式会话文件
- 本工具会登录网络设备执行命令，请确认已获设备授权并优先使用只读账号

MIT License 开源，欢迎 Star、Issue 和 PR。
```
