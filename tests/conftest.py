# -*- coding: utf-8 -*-
"""pytest 入口：把仓库根加进 sys.path，测试只用假数据、不连真实设备。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
