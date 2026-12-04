#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GithubStar 数据同步 + 自动归类

输入（data/ 目录）：
  stars_raw.json          - `gh api --paginate user/starred` 的 NDJSON 原始输出（每次同步覆盖）
  recommendations.jsonl   - 每日热点推荐项目，一行一条（由 cron 每日追加）
输出：
  repos.json              - 单一事实源：{full_name, url, description, language, stars,
                            topics, category, source, added_at, note}

用法：
  python3 scripts/sync.py            # 同步/合并 + 归类，写 data/repos.json
  python3 scripts/sync.py --report   # 额外打印分类统计与未归类清单
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
REPOS = DATA / "repos.json"

# ── 分类定义（顺序即优先级） ────────────────────────────────────────────
CATEGORIES = [
    "飞控与无人机",
    "电磁仿真与超表面",
    "嵌入式与单片机",
    "硬件设计与 EDA",
    "无线通信与感知",
    "AI Agent 与 LLM 工具链",
    "知识管理与笔记",
    "AI 模型与视觉",
    "开发工具与系统资源",
]

# 关键词规则：命中任一即归入该类（按 CATEGORIES 顺序判定）
RULES: dict[str, list[str]] = {
    "飞控与无人机": [
        "ardupilot", "px4", "crazyflie", "drone", "quadrotor", "multicopter", "uav",
        "flight controller", "飞控", "无人机", "ego-planner", "dronebridge", "langostino",
        "swiftwing", "图传遥控", "bittensor", "lime", "nano quadcopter", "mission planner",
        "quadruped", "robotic arm", "robot arm", "机械臂", "四足",
    ],
    "嵌入式与单片机": [
        "embedded", "mcu", "microcontroller", "micro-python", "micropython", "rtos",
        "zephyr", "freeRTOS", "esp32", "esp8266", "stm32", "cortex-m", "risc-v", "ch32v",
        "bouffalo", "bl702", "rt-thread", "arduino", "firmware", "tinyml", "lvgl", "littlevgl",
        "toit", "renode", "eide", "openmv", "camera module", "单片机", "嵌入式", "m0sense",
        "probe-rs", "openocd", "hardware-in-the-loop", "real board", "liet", "i2c", "spi",
        "cnc", "grbl", "gcode", "g-code", "klipper", "marlin", "stepper", "数控", "3d printer",
    ],
    "硬件设计与 EDA": [
        "kicad", "altium", "pcb", "eda", "easyeda", "嘉立创", "schematic", "bom",
        "opencascade", "occt", "cad", "dwg", "dxf", "shapr3d", "atopile", "ardep",
        "kistack", "circuit", "电路", "原理图", "3d printing",
    ],
    "无线通信与感知": [
        "wifi", "wi-fi", "csi", "lora", "nrf24", "zigbee", "bluetooth", "gnss", "gps",
        "rtklib", "imu", "slimevr", "nanomsg", "vofa", "serial debug", "telemetry",
        "datalink", "sdr", "rf ", "radar", "感知",
    ],
    "电磁仿真与超表面": [
        "cst studio", "cst", "fdtd", "metamaterial", "metasurface", "hfss", "antenna",
        "electromagnetic", "微波", "仿真", "absorber", "rcs", "polarization", "photonics",
        "超表面", "吸波", "电磁",
    ],
    "知识管理与笔记": [
        "obsidian", "notebooklm", "note-taking", "knowledge graph", "knowledge base", "wiki",
        "second brain", "pkm", "tutor", "笔记", "知识", "book", "tutorial", "handbook",
        "learning-notes", "guide", "教程", "教材", "awesome-",
    ],
    "AI Agent 与 LLM 工具链": [
        "agent", "llm", "mcp", "model context protocol", "claude", "codex", "openai",
        "copilot", "harness", "prompt", "skill", "openclaw", "opencode", "cline", "qwen-code",
        "spec-driven", "deep research", "computer use", "browser for ai", "scraping",
    ],
    "AI 模型与视觉": [
        "segment anything", "segment-anything", "yolo", "diffusion", "speech", "asr", "tts",
        "vocoder", "fine-tune", "finetune", "inference", "onnx", "gguf", "transformer",
        "reinforcement learning", "monocular", "view synthesis", "image", "vision", "nlp",
        "model compression", "quantization", "语音", "识别", "视觉",
    ],
}

# 人工校正：full_name -> 分类（优先级最高，用于规则误判的个案）
OVERRIDES: dict[str, str] = {
    # ---- 2026-12-05：本轮 20 条，待归类 3 条 ----
    # 硬件设计与 EDA（ASIC/RTL 形式化验证工具，与 verilator/yosys/OpenROAD 同口径）
    "brentius/asiclib": "硬件设计与 EDA",
    # 无线通信与感知（Aqara FP2 毫米波雷达 HA 集成，雷达感知口径，与 mmWave/radar 同口径）
    "sfortis/fp2-companion": "无线通信与感知",
    # 嵌入式与单片机（电子纸/NFC 刷图工具，成品外设改造口径，与 e-paper/固件 同口径）
    "imyhui/eink-qpoll-flash": "嵌入式与单片机",
    # ---- 2026-11-26：本轮 20 条，预判性写入 8 条 ----
    # 无线通信与感知（AirPods 头部姿态当鼠标，BLE HID 逆向 + IMU 口径）
    "starman-tech/Mousepods": "无线通信与感知",
    # 嵌入式与单片机（FOC 驱动板 + 关节固件，执行器/电机口径）
    "yzytz17/1.5-joint-module": "嵌入式与单片机",
    # 嵌入式与单片机（RK3588 NPU 上跑 LLM 推理，边缘嵌入式而非 PC 工具链）
    "happyme531/open_rknpu2_lm_infer": "嵌入式与单片机",
    # 飞控与无人机（ROS2 兼容的机器人中间件）
    "podomy/weld": "飞控与无人机",
    # 飞控与无人机（LiDAR SLAM 建图 + Nav2 导航控制台）
    "Leonhart999/slam-autonav-console": "飞控与无人机",
    # 飞控与无人机（相机图像在 LiDAR 点云中定位，机器人无 GNSS 定位）
    "ori-drs/drs-vpt": "飞控与无人机",
    # 无线通信与感知（按 OUI 扫周边蓝牙/无线设备，不是无人机项目）
    "colonelpanichacks/oui-spy-recon-app": "无线通信与感知",
    # 硬件设计与 EDA（RTL 到 GDSII 的数字 ASIC 子系统参考工程）
    "FLASHICON/industry-style-digital-asic-subsystem-rtl-to-gdsii": "硬件设计与 EDA",
    # 嵌入式与单片机（SSD1681 电子纸高速刷新驱动，中文简介无 ASCII 关键词会落待归类）
    "PinkiePie1/SmoothEPD": "嵌入式与单片机",
    # 无线通信与感知（SDR 接收机，中文简介里只有「软件无线电」）
    "CasualArclamp/DecLAB": "无线通信与感知",
    # ---- 2026-11-21：本轮 20 条，待归类 5 条 ----
    # 嵌入式与单片机（Kindle 电子书排版/晨报生成器，电子纸应用口径）
    "CasaVargas/deckle": "嵌入式与单片机",
    # 嵌入式与单片机（Home Assistant 电子纸购物清单卡片，与其它电子纸件同口径）
    "misterm2310/einkaufslisten-card": "嵌入式与单片机",
    # 硬件设计与 EDA（Xilinx 7 系列 FPGA 的 PCIe Endpoint 软核，FPGA/HDL 口径）
    "regymm/pci_eerie": "硬件设计与 EDA",
    # 嵌入式与单片机（复旦微无源电子纸 NFC 刷图工具，与其它电子纸件同口径）
    "solar2ain/ink-nfc-fmsc-by-pn532": "嵌入式与单片机",
    # 嵌入式与单片机（NFC 直刷四色墨水屏手机壳，与其它电子纸件同口径）
    "yhl88890/qpoll-lite": "嵌入式与单片机",
    # ---- 2026-11-19：本轮 20 条，待归类 1 条 ----
    # 飞控与无人机（Semtech LR2021 上的 ExpressLRS 双频 TX/RX 固件，遥控链路口径）
    "GlassOnTin/lr2021-elrs": "飞控与无人机",
    # ---- 2026-11-18：本轮 20 条，待归类 7 条 + 规则误判 1 条 + 口径一致性 2 条 ----
    # 无线通信与感知（HamSphere 虚拟业余无线电台，ham 口径）
    "alimahi360/hamsphere-virtual-radio": "无线通信与感知",
    # 无线通信与感知（自托管的业余无线电网络点名 Web 应用，ham 口径）
    "Constant-Digital-Holdings-LLC/hamlive-oss": "无线通信与感知",
    # 无线通信与感知（离线 IQ 频谱分析仪桌面件，与 xmikos/qspectrumanalyzer 同口径）
    "mohammadHaghpanah/SpectrumAnalyzer": "无线通信与感知",
    # 嵌入式与单片机（Xteink X4 Pro 电子纸整机固件，与其它电子纸件同口径）
    "manuelx900/CrossNext": "嵌入式与单片机",
    # 嵌入式与单片机（reMarkable 电子纸主屏/应用平台，与其它电子纸件同口径）
    "boangs/remarkable-space": "嵌入式与单片机",
    # 嵌入式与单片机（Kindle 电子纸棋类应用，与其它电子纸件同口径）
    "thaibm/eink-chess": "嵌入式与单片机",
    # 嵌入式与单片机（KOReader 电子纸手写/批注插件，与 paperpaw 等电子纸件同口径）
    "EmirErtorer/ink-away.koplugin": "嵌入式与单片机",
    # 嵌入式与单片机（文石 BOOX 电子纸手写笔记本，与其它电子纸件同口径）
    "senihdal34/DeusNotebook": "嵌入式与单片机",
    # 飞控与无人机（宇树 H2 人形机器人全身运动控制部署，机器人口径）
    "QinnyuLan/SONIC_unitree_h2": "飞控与无人机",
    # 开发工具与系统资源（可嵌入的 arm64 翻译/仿真 VM 引擎，规则因「仿真」误进电磁仿真）
    "oneamendez/crate": "开发工具与系统资源",
    # ---- 2026-11-17：本轮 20 条，待归类 5 条 + 规则误判 3 条 + 口径一致性 3 条 ----
    # 无线通信与感知（业余无线电手台的跨平台控制/信道编程，射频收发口径）
    "Ylianst/HTCommander": "无线通信与感知",
    # 无线通信与感知（业余无线电操作日志本，与 ham 口径一致）
    "GregTroar/OpsLog": "无线通信与感知",
    # 嵌入式与单片机（华为四色墨水屏的 NFC 刷新工具，与其它电子纸整机同口径）
    "ZhaoGY-N/huawei-nfc-eink-android-app": "嵌入式与单片机",
    # 嵌入式与单片机（Kindle/Kobo/reMarkable 电子纸固件 QEMU 模拟器，与其它电子纸件同口径）
    "katadelos/eink-emulator": "嵌入式与单片机",
    # 硬件设计与 EDA（开源逻辑分析仪仪器，与 enjoy-digital/slogic16u3 同口径）
    "Doukeyi-X/OpenSourceLogic-CH32H417": "硬件设计与 EDA",
    # 飞控与无人机（ROS 2 移动机器人安装器，与 2026-11-14 的 azerbenali/wsl 同口径）
    "runtimerobotics/ros2_gui_installer": "飞控与无人机",
    # 嵌入式与单片机（QEMU 里的 ESP32 电子纸固件模拟器；简介含「仿真」触发电磁规则，属规则误判）
    "serialx/eink-qemu": "嵌入式与单片机",
    # 嵌入式与单片机（电子纸驱动 IC 逆向；简介含「笔记」触发知识管理规则，属规则误判）
    "Natsuki-Min/jd79665aa-driver": "嵌入式与单片机",
    # 无线通信与感知（业余无线电收发机固件，射频收发口径）
    "sq6emm/icom-custom-firmware": "无线通信与感知",
    # 无线通信与感知（ESP32-P4 手持 RTL-SDR 接收机固件，与 flightscope-public 同口径）
    "John-ODell/esp32-p4-rtl-sdr": "无线通信与感知",
    # 无线通信与感知（业余无线电通联的神经网络降噪，射频信号处理口径）
    "e04/HamNoise": "无线通信与感知",
    # ---- 2026-11-14：本轮 20 条，待归类 3 条 ----
    # 无线通信与感知（宝锋 DM-32UV 对讲机 P25 固件，射频收发口径）
    "tylerwatt12/Open25-DM32": "无线通信与感知",
    # 飞控与无人机（ROS 2 仓储移动机器人 + LiDAR SLAM，与 ros2/navigation2 同口径）
    "azerbenali/wsl": "飞控与无人机",
    # 硬件设计与 EDA（FPGA SerDes 的 VHDL 实验，HDL 设计口径，与 yosys/verilator 同口径）
    "BerkmKuzu1/Serdes-Practice": "硬件设计与 EDA",
    # ---- 2026-11-13：本轮 20 条，待归类 1 条 + 1 条规则误判 ----
    # 硬件设计与 EDA（开源逻辑分析仪 FPGA gateware/仪器工具，与 verilator/yosys/OpenROAD 同口径）
    "enjoy-digital/slogic16u3": "硬件设计与 EDA",
    # 硬件设计与 EDA（VHDL 仿真器；简介含「仿真」触发电磁规则，属规则误判，与 verilator/iverilog 同口径）
    "ru551n/yavs": "硬件设计与 EDA",
    # ---- 2026-11-09：本轮 20 条，待归类 3 条 ----
    # 嵌入式与单片机（PS5 Zen2 SoC 裸机引导 XNU，属裸机固件/bring-up）
    "rodri0x/ps5-hackintosh": "嵌入式与单片机",
    # 无线通信与感知（QRP 短波收发机固件，射频收发口径）
    "Guru-RF/OpenX6X00": "无线通信与感知",
    # 无线通信与感知（树莓派手持 ADS-B 航班接收机，射频接收口径）
    "nathanmarlor/flightscope-public": "无线通信与感知",
    # ---- 2026-11-06：本轮 20 条，待归类 3 条 ----
    # 硬件设计与 EDA（开源 FPGA IP 生成器，与 verilator/yosys/OpenROAD 同口径）
    "lnis-uofu/OpenFPGA": "硬件设计与 EDA",
    # 硬件设计与 EDA（BLDC 电机绕线机，线圈/电机自制的制造工艺设备）
    "aotenjo-xyz/winder": "硬件设计与 EDA",
    # 飞控与无人机（集成 ELRS 的双有刷电调，与 ExpressLRS/bldc 同口径）
    "frank26080115/Shrew-Dual-Brushed-ESC-with-ELRS": "飞控与无人机",
    # 硬件设计与 EDA（开源电力电子工具/项目清单；简介里的 electronics 触发电磁规则，属误判）
    "upb-lea/awesome-open-source-power-electronics": "硬件设计与 EDA",
    # ---- 2026-11-05：本轮 20 条，待归类 3 条 + 5 条规则误判 ----
    # 飞控与无人机（ROS 2 的 Rust 绑定，与 robotics_essentials_ros2 同口径）
    "ros2-rust/ros2_rust": "飞控与无人机",
    # 无线通信与感知（USRP SDR 硬件驱动，与 SoapySDR 同口径）
    "EttusResearch/uhd": "无线通信与感知",
    # 硬件设计与 EDA（SystemVerilog RTL 组件库，HDL 设计基础设施）
    "bespoke-silicon-group/basejump_stl": "硬件设计与 EDA",
    # 无线通信与感知（SDR 硬件抽象层；`sdrangel` 同为 SDR 工具，历史误落飞控，一并纠正）
    "pothosware/SoapySDR": "无线通信与感知",
    "f4exb/sdrangel": "无线通信与感知",
    # 硬件设计与 EDA（版图/IC 工具；简介里的「电磁器件」触发电磁规则，属误判）
    "KLayout/klayout": "硬件设计与 EDA",
    # 硬件设计与 EDA（8 位机/Verilog IDE；简介里的「仿真」触发电磁规则，属误判）
    "8bitworkshop/8bitworkshop": "硬件设计与 EDA",
    # 嵌入式与单片机（FOC 电机驱动板，与 vedderb/bldc、simplefoc/Arduino-FOC 同口径）
    "simplefoc/SimpleFOCMini": "嵌入式与单片机",
    "Source-Robotics/Spectral-Micro-BLDC-controller": "嵌入式与单片机",
    # ---- 2026-11-02：本轮 20 条，待归类 2 条 ----
    # 嵌入式与单片机（16 串 LFP 储能电池包 BMS 固件，MCU 固件工程）
    "Lin-Chai49/pack-bms": "嵌入式与单片机",
    # 嵌入式与单片机（RP2350 换芯改机固件 + 显示驱动）
    "VIPnytt/Kortlinje": "嵌入式与单片机",
    # ---- 2026-11-01：本轮 20 条，待归类 2 条 ----
    # 飞控与无人机（整机机器人开源资料，与 Xiaomi-Robotics-1 同口径）
    "XiaomiRobotics/Xiaomi-Robotics-U0": "飞控与无人机",
    # 飞控与无人机（ELRS 链路官方文档站，与 ExpressLRS/ExpressLRS 同口径）
    "ExpressLRS/Docs": "飞控与无人机",
    # ---- 2026-10-31：本轮 20 条，待归类 3 条 ----
    # 飞控与无人机（整机机器人开源代码，本仓无机器人分类，与 TNY-360/quadruped 同口径）
    "XiaomiRobotics/Xiaomi-Robotics-1": "飞控与无人机",
    # 无线通信与感知（超声相控阵声呐＝相控阵波束成形的感知硬件，与 radar/感知 同口径）
    "tornyol/lesonar2": "无线通信与感知",
    # 硬件设计与 EDA（Vivado/Zynq/PYNQ 工程可视化分析，与 yosys/verilator 同口径）
    "al-nafisah/fpga-project-analyzer": "硬件设计与 EDA",
    # ---- 2026-10-30：本轮 20 条，待归类 6 条 + 旧 star 件 1 条 ----
    # 硬件设计与 EDA（FPGA 的 VHDL 库 + FPGA 压缩缓存 RTL，与 verilator/yosys 同口径）
    "hdl4fpga/hdl4fpga": "硬件设计与 EDA",
    "mohammed-gweaa/compressed-cache-fpga": "硬件设计与 EDA",
    # 嵌入式与单片机（仪器侧上位机 + 手持示波器固件，与 10-24 iio-oscilloscope 同口径）
    "PXLogic/PXView": "嵌入式与单片机",
    "rosenrot00/OpenScope-2C23T": "嵌入式与单片机",
    # 嵌入式与单片机（一体化伺服电机驱动/舵机 ros2_control 驱动，与 servomotor 同口径）
    "htchr/waveshare_servos": "嵌入式与单片机",
    # 飞控与无人机（MAVLink 数据服务化，属飞控协议生态）
    "mavlink/mavlink2rest": "飞控与无人机",
    # 开发工具与系统资源（开源贡献者培养计划，非硬件项目；本仓自动归类规则无匹配词）
    "missionhub-oss/mfcp": "开发工具与系统资源",
    # ---- 2026-10-29：本轮 20 条，待归类 6 条（名称与描述都不含分类关键词表里的词）----
    # 硬件设计与 EDA（FPGA 网络协议栈 HDL + VHDL 的 Python AST 模型，与 yosys/verilator 同口径）
    "fpgasystems/fpga-network-stack": "硬件设计与 EDA",
    "VHDL/pyVHDLModel": "硬件设计与 EDA",
    # 无线通信与感知（Thread 组网例程 + nRF52 OpenThread 最小工程）
    "openthread/ot-nrf528xx": "无线通信与感知",
    "ArthFink/nrf52840-OpenThread": "无线通信与感知",
    # 嵌入式与单片机（开源小板补 PlatformIO board 定义，属嵌入式工具链）
    "ICantMakeThings/Nicenano-NRF52-Supermini-PlatformIO-Support": "嵌入式与单片机",
    # 电磁仿真与超表面（Smith 圆图阻抗匹配/S 参数工具，与 openEMS/HFSS 同口径）
    "niyeradori/QuickSmith-Web": "电磁仿真与超表面",
    # ---- 2026-10-28：本轮 20 条，待归类 1 条 + 旧 star 件 3 条 ----
    # 硬件设计与 EDA（GHDL 的 VHDL 综合插件，与 yosys/verilator 同口径）
    "ghdl/ghdl-yosys-plugin": "硬件设计与 EDA",
    # 硬件设计与 EDA（三件分体/一体键盘 PCB 工程，与 gh60/keyboard-pcb 同口径）
    "Bastardkb/Charybdis": "硬件设计与 EDA",
    "sekigon-gonnoc/torabo-tsuki-lp": "硬件设计与 EDA",
    "cormoran/dya-dash-keyboard": "硬件设计与 EDA",
    # ---- 2026-10-27：本轮 20 条，待归类 3 条（名称与描述都不含分类关键词表里的词）----
    # 硬件设计与 EDA（Verilog/SystemVerilog 编辑器支持 + 流片提交模板，与 verilator/yosys 同口径）
    "mshr-h/vscode-verilog-hdl-support": "硬件设计与 EDA",
    "TinyTapeout/ttihp-verilog-template": "硬件设计与 EDA",
    # 嵌入式与单片机（nRF52840 私有 2.4G 键盘固件，与其它无线外设固件同口径）
    "BrianLChen/nRF52840-2.4GKeyboard": "嵌入式与单片机",
    # ---- 2026-10-26：本轮 20 条，待归类 4 条（名称与描述都不含分类关键词表里的词）----
    # 硬件设计与 EDA（原厂 FPGA HDL 参考设计，与 verilator/yosys/OpenFPGA 同口径）
    "analogdevicesinc/hdl": "硬件设计与 EDA",
    # 硬件设计与 EDA（回流焊台属硬件制造工具，与 soldering/PCB 打样同口径）
    "puzrin/reflow_micro": "硬件设计与 EDA",
    # 嵌入式与单片机（一体化伺服电机＝电机+驱动+编码器固件，与 FOC 驱动同口径）
    "tomrodinger/servomotor": "嵌入式与单片机",
    # 飞控与无人机（轮式/全向机器人平台，本仓无机器人分类，与其他 quadruped/rover 同落此格）
    "TNY-Robotics/TNY-360": "飞控与无人机",
    # ---- 2026-10-25：本轮 20 条，待归类 3 条 + 旧 star 件 1 条 ----
    # 硬件设计与 EDA（云端 FPGA 开发套件与 VHDL 语言服务器，与 yosys/verilator 同口径）
    "aws/aws-fpga": "硬件设计与 EDA",
    "VHDL-LS/rust_hdl": "硬件设计与 EDA",
    # 飞控与无人机（ELRS Backpack 与竞速计时系统的联动，属遥控链路生态）
    "i-am-grub/vrxc_elrs": "飞控与无人机",
    # 开发工具与系统资源（VS Code 主题扩展，非硬件项目）
    "bwya77/vscode-dark-islands": "开发工具与系统资源",
    # ---- 2026-10-24：本轮 20 条，待归类 1 条 + 规则误判 1 条 ----
    # 硬件设计与 EDA（厂商元件符号/封装库，与 kicad-footprints 同口径；规则误判进「飞控与无人机」）
    "OLIMEX/KiCAD": "硬件设计与 EDA",
    # 嵌入式与单片机（IIO 设备的示波器上位机，与仪器侧固件/上位机同口径）
    "analogdevicesinc/iio-oscilloscope": "嵌入式与单片机",
    # ---- 2026-10-23：本轮 19 条，待归类 2 条（名称不含分类关键词表里的词） ----
    # 硬件设计与 EDA（开源 FPGA 布局布线，与 yosys/verilator 同口径）
    "YosysHQ/nextpnr": "硬件设计与 EDA",
    # 嵌入式与单片机（FPGA 侧 FOC 电机控制，与其它 FOC 驱动同口径）
    "Xilinx/foc-motor-ctrl": "嵌入式与单片机",
    # ---- 2026-10-22：本轮 20 条，待归类 4 条 + 规则误判 2 条 ----
    # 嵌入式与单片机（FOC/BLDC 电机驱动固件，与 VESC / ODrive 同口径）
    "motionlayer/Tinymovr": "嵌入式与单片机",
    "dukelec/cdfoc": "嵌入式与单片机",
    "mark-belbin/motor-controller": "嵌入式与单片机",
    "shamansystems/Cheap-FOCer-2": "嵌入式与单片机",
    "shamansystems/Cheap-FOCer": "嵌入式与单片机",
    # 硬件设计与 EDA（FPGA DMA 调试工具，非电磁仿真）
    "sercanarga/fpga-dma-multi-tool": "硬件设计与 EDA",
    # 开发工具与系统资源（开源贡献培养计划，非硬件项目）
    "processmission-intern/mission-forge": "开发工具与系统资源",
    # ---- 2026-10-21：本轮 18 条，待归类 8 条（描述为中文简介，关键词表未覆盖 CNC/Klipper 类） ----
    # 嵌入式与单片机（CNC/3D 打印运动控制上位机与配置层，与 Klipper3d/klipper、Prusa-Firmware 同口径）
    "cncjs/cncjs": "嵌入式与单片机",
    "jschuh/klipper-macros": "嵌入式与单片机",
    "Frix-x/klippain": "嵌入式与单片机",
    "Nikolay-Kha/PyCNC": "嵌入式与单片机",
    # 嵌入式与单片机（老仪器固件重写：回流焊炉温控固件，与 Reflow-Oven-Controller 同口径）
    "UnifiedEngineering/T-962-improvements": "嵌入式与单片机",
    # 飞控与无人机（机器人域整机：四足/双臂，与 XLeRobot / PAROL6 同口径）
    "ToanTech/py-apple-quadruped-robot": "飞控与无人机",
    "BCN3D/BCN3D-Moveo": "飞控与无人机",
    "liyiteng/AlohaMini": "飞控与无人机",
    # 硬件设计与 EDA（示波器厂商固件数据解析工具，仪器侧同口径）
    "zelea2/rigol_vendor_bin": "硬件设计与 EDA",
    # ---- 2026-10-20：本轮 20 条，待归类 2 条 ----
    # 飞控与无人机（步进电机六轴机械臂，与 Faze4 / PAROL6 机器人域整机同口径）
    "SkyentificGit/SmallRobotArm": "飞控与无人机",
    # 嵌入式与单片机（太阳能充电控制器蓝牙取数，与 Solar2MQTT-ESP8266 同口径）
    "cyrils/renogy-bt": "嵌入式与单片机",
    # ---- 2026-10-19：本轮 20 条，待归类 4 条 + 规则误判 3 条 + star 新增 2 条 ----
    # 嵌入式与单片机（树莓派 + RFID 读卡整机，与 miguelbalboa/rfid 同口径）
    "MiczFlor/RPi-Jukebox-RFID": "嵌入式与单片机",
    # 嵌入式与单片机（闭环步进驱动板硬件 + 固件，与 FOC-Servo / StepperDriver 同口径）
    "makerbase-motor/MKS-SERVO42D-57D": "嵌入式与单片机",
    # 飞控与无人机（机器人域整机：六轴机械臂，与 PAROL6 / XLeRobot 同口径）
    "Source-Robotics/Faze4-Robotic-arm": "飞控与无人机",
    # AI 模型与视觉（红外测温 + 人脸 ROI 检测，与 MFNet-pytorch 同口径）
    "GW-Wang-thu/Temperature-Monitor-System-based-on-Infrared-Camera-and-Face-Detection": "AI 模型与视觉",
    # 无线通信与感知（RFID/NFC 标签读取与逆向，与 proxmark3 同口径）
    "Bambu-Research-Group/RFID-Tag-Guide": "无线通信与感知",
    # 无线通信与感知（雷达信号仿真，与 Ttl/fmcw3 同口径；误命中「仿真」进电磁）
    "liynjy/FMCW-Radar-Simulator": "无线通信与感知",
    # 开发工具与系统资源（用户自有仓库）
    "JOEYZYC/VibNode": "开发工具与系统资源",
    "JOEYZYC/Hello": "开发工具与系统资源",
    # ---- 2026-10-18：本轮 20 条，待归类 3 条（描述为中文简介，关键词表未覆盖）+ star 新增 3 条 ----
    # 硬件设计与 EDA（FPGA/JTAG 调试与数字电路设计，与 gaelco-fpga / jtagulator 同口径）
    "Xilinx/XilinxVirtualCable": "硬件设计与 EDA",            # XVC 协议：TCP/IP 远程 JTAG 线缆
    "viveris/jtag-boundary-scanner": "硬件设计与 EDA",         # JTAG 边界扫描 / BSDL 板级互连测试
    "Si7li/MNIST-Neural-Network-On-FPGA": "硬件设计与 EDA",    # VHDL 实现的 FPGA 神经网络推理
    # 开发工具与系统资源（用户自有仓库：个人站点/README 卡片/本清单仓库）
    "JOEYZYC/joeych-readme-cards": "开发工具与系统资源",
    "JOEYZYC/joeych-pages": "开发工具与系统资源",
    "JOEYZYC/GithubStar": "开发工具与系统资源",
    # 飞控与无人机（陀螺仪数据视频增稳，FPV/运动相机后处理，与 fpv / 图传线同口径）
    "gyroflow/gyroflow": "飞控与无人机",
    # ---- 2026-10-17：本轮 20 条，待归类 4 条 + 规则误判 1 条 ----
    # 无线通信与感知（RFID/NFC 射频读写与嗅探平台，与 RF-WISE 的 RFID 感知同口径）
    "RfidResearchGroup/proxmark3": "无线通信与感知",          # Proxmark3 Iceman：RFID/NFC 读写嗅探硬件 + 固件
    # 飞控与无人机（机器人域整机平台，与 jumper / openarm 同口径）
    "Vector-Wangel/XLeRobot": "飞控与无人机",                 # 双机械臂 + 移动底盘家庭机器人（约 660 美元）
    "Source-Robotics/PAROL6-Desktop-robot-arm": "飞控与无人机",  # 桌面六轴机械臂（误命中「3d printing」进 EDA）
    # 嵌入式与单片机（调试探针工具，与 openocd / probe-rs 同口径）
    "grandideastudio/jtagulator": "嵌入式与单片机",           # JTAG/SWD/UART 引脚自动探测工具
    # AI 模型与视觉（RGB-T 视觉模型，与 sRGB-TIR 同口径）
    "haqishen/MFNet-pytorch": "AI 模型与视觉",                # RGB-热红外双光融合语义分割网络
    # ---- 2026-10-16：本轮 20 条，待归类 5 条（描述为中文简介，关键词表未覆盖）----
    # 无线通信与感知（SDR/ISM 频段接收与信号处理，与 sdrmm / liquid-dsp 同口径）
    "gnuradio/gnuradio": "无线通信与感知",                    # GNU Radio 软件无线电信号处理生态
    "merbanan/rtl_433": "无线通信与感知",                     # ISM 频段（433/868MHz）无线设备信号解码
    # 嵌入式与单片机（工业总线伺服驱动固件与实时控制接入，与 FOC-Servo 同口径）
    "kubabuda/ecat_servo": "嵌入式与单片机",                  # 开源 EtherCAT CiA402 伺服驱动器固件
    "ICube-Robotics/ethercat_driver_ros2": "嵌入式与单片机",   # EtherCAT 从站接入 ros2_control 硬件接口
    # 硬件设计与 EDA（FPGA/Verilog 数字电路设计，与 gaelco-fpga 同口径）
    "ZipCPU/dpll": "硬件设计与 EDA",                          # FPGA 上的数字锁相环（PLL）Verilog 项目集
    # ---- 2026-10-15：本轮 20 条，待归类 2 条 + 2 条规则误判 ----
    # 飞控与无人机（机器人域：整机平台与数据工具，与 navigation2 / OctoPlanner3D-ROS2 / openarm 同口径）
    "KingKongRobotics/jumper": "飞控与无人机",             # 开源螃蟹形机器人整机软硬件
    "Hebbian-Robotics/hflow": "飞控与无人机",              # 机器人 AI 训练数据质量校验 SDK
    "ManfredCh/Lyapunov": "飞控与无人机",                  # 3D 原生机器人与仿真工作台（误命中「仿真」）
    # 嵌入式与单片机（ESP32-P4 显示/触摸板级示例；误命中 CST9220 触摸芯片里的「cst」）
    "caesar-empereur/esp32p4-2inch-amoled-lvgl": "嵌入式与单片机",  # ESP32-P4 + AMOLED + LVGL 9 示例工程
    # ---- 2026-10-14：本轮 20 条，待归类 6 条（描述为中文简介/关键词表未覆盖）----
    # 嵌入式与单片机（FOC 电机驱动固件、MCU 级精密时间同步固件）
    "SimeonSimeonovIvanov/FOC-Servo": "嵌入式与单片机",        # PMSM 交流伺服 FOC 驱动（纯 C，电流环/速度环）
    "IMS-AS-LUH/t41-ptp": "嵌入式与单片机",                    # Teensy 4.1 上的 IEEE1588 PTP 时间同步固件
    # 飞控与无人机（三维路径规划算法的 ROS 2 封装，与 nav2 / openarm 同口径）
    "JackJu-HIT/OctoPlanner3D-ROS2": "飞控与无人机",           # OctoPlanner3D 三维规划算法的 ROS 2 封装
    # 无线通信与感知（频谱监测传感器，与 qrm-logger 同口径）
    "NTIA/scos-sensor": "无线通信与感知",                      # NTIA 官方频谱监测传感器参考实现（SCOS）
    # 电磁仿真与超表面（天线阵列波束成形、可重构智能表面，与 RIS 类同口径）
    "splithor1zon/hybrid-beamforming": "电磁仿真与超表面",      # 大规模天线阵列混合（数字+模拟）波束成形
    "snowztail/riscatter-unifying-backscatter-communication-and-reconfigurable-intelligent-surface": "电磁仿真与超表面",  # RIS + 反向散射统一建模
    # ---- 2026-10-13：本轮 20 条 + star 抓取新增，待归类 2 条 ----
    # 无线通信与感知（GNU Radio 射频干扰监测，与 sdrmm/qrm 类同口径）
    "DL5LZ/qrm-logger": "无线通信与感知",     # GNU Radio 的射频干扰（RFI）监测与记录
    # 开发工具与系统资源（逆向工程工具，非嵌入式固件本体）
    "NationalSecurityAgency/ghidra": "开发工具与系统资源",     # 软件逆向工程套件（GHIDRA）
    # ---- 2026-10-12：本轮 20 条，待归类 1 条（描述为中文简介，关键词表未覆盖）----
    # 硬件设计与 EDA（射频功放板设计文件，与 bg3mdo 23cm 功放 / marcoreps 低噪放同口径）
    "StrontiumGroup/GaN-RF-amplifier-": "硬件设计与 EDA",     # 超冷原子实验用 GaN 高功率射频功放
    # ---- 2026-10-11：本轮 20 条，待归类 3 条（描述为中文简介，关键词表未覆盖）----
    # 无线通信与感知（SDR/雷达接收侧，与 sdrmm 同口径）
    "Evrytania/LTE-Cell-Scanner": "无线通信与感知",     # 低性能前端可用的 LTE 小区扫描器（SDR 接收）
    "Ttl/fmcw3": "无线通信与感知",                     # 双通道 6GHz FMCW 雷达设计文件（含射频前端与数字处理）
    # 嵌入式与单片机（Teensy 平台的运动控制库）
    "luni64/TeensyStep": "嵌入式与单片机",             # Teensy 高速步进电机驱动库
    # ---- 2026-10-10：本轮 20 条，待归类 6 条（描述为中文简介，关键词表未覆盖）----
    # 飞控与无人机（机器人域：导航栈本体，与 openarm / ASPIRE 同口径）
    "ros-navigation/navigation2": "飞控与无人机",            # ROS 2 导航框架 Nav2（代价地图/规划/行为树）
    # 无线通信与感知（SDR 属射频收发，与 sdrmm 同口径）
    "jgaeddert/liquid-dsp": "无线通信与感知",                # SDR 数字信号处理库（滤波器/调制解调/纠错码）
    "cariboulabs/cariboulite": "无线通信与感知",             # 树莓派 40 针 SDR 扩展板（6GHz Tx/Rx）
    # 嵌入式与单片机（仪器复用软件，与 open-5012h / ThunderScope 同口径）
    "rheslip/PyDSA": "嵌入式与单片机",                       # 用 Python 把 Rigol DS1000 示波器当频谱仪
    # 电磁仿真与超表面（射电阵列的电磁仿真与可见度数据处理）
    "MWATelescope/mwa_hyperdrive": "电磁仿真与超表面",       # MWA 射电望远镜阵列干涉校准（Rust）
    "RadioAstronomySoftwareGroup/pyuvdata": "电磁仿真与超表面",  # 干涉测量可见度数据统一读写接口
    # ---- 2026-10-09：本轮 17 条，待归类 1 条 + 用户新 star 未归类 1 条 ----
    # 硬件设计与 EDA（HDL/FPGA 关键词不在 RULES 表内，中文简介未含命中词）
    "jlrh/gaelco-fpga": "硬件设计与 EDA",                    # Gaelco 街机基板 FPGA 复刻核心（Verilog）
    # 嵌入式与单片机（示波器仪器，描述为占位文本、无关键词）
    "EEVengers/ThunderScope": "嵌入式与单片机",               # 4 通道 1GS/s 开源示波器（延续 open-5012h 的归类口径）
    # ---- 2026-10-08：本轮 30 条，待归类 6 条 + 关键词误判 5 条 ----
    # 电磁仿真与超表面（阵列/天线模块与 THz 信道建模，描述未含命中词）
    "Avnet/Fujikura-beamforming": "电磁仿真与超表面",       # 5G 毫米波相控阵天线模块开发平台
    "gaozhen16/a.liao-jsac21": "电磁仿真与超表面",          # THz 超大规模 MIMO 论文代码
    # 嵌入式与单片机（仪器固件 / CPU 模拟器被 "simulation" 误吃进电磁）
    "ataradov/open-5012h": "嵌入式与单片机",                # 手持示波器替代固件（逆向原厂固件）
    "unicorn-engine/unicorn": "嵌入式与单片机",             # 多架构 CPU 模拟器框架（被「电磁仿真」关键词误判）
    # 飞控与无人机（机器人域：机械臂与机器人技能发现）
    "enactic/openarm": "飞控与无人机",                      # 完全开源人形机械臂（硬件 + 软件）
    "NVlabs/ASPIRE": "飞控与无人机",                        # 机器人技能自动发现（被 AI 关键词误判进嵌入式）
    # 硬件设计与 EDA（RTL 生成器与 ASIC/FPGA 设计 Skills 不在关键词表）
    "chipsalliance/rocket-chip": "硬件设计与 EDA",          # RISC-V Rocket 处理器核生成器
    "nguyenquanicd/VLSIT_CODEX_CLAUDE_SKILLS": "硬件设计与 EDA",  # ASIC/FPGA 设计 AI Skills（内容属硬件设计）
    # 无线通信与感知（SDR 属射频收发，比「嵌入式」更贴切）
    "Newspicel/sdrmm": "无线通信与感知",                    # 模块化客户端-服务端软件无线电
    # AI Agent 与 LLM 工具链（检索底座与索引引擎）
    "alibaba/zvec": "AI Agent 与 LLM 工具链",               # 进程内轻量向量数据库
    "xerj-org/xerj": "AI Agent 与 LLM 工具链",              # 面向 AI 数据检索的自动索引引擎
    # ---- 2026-10-07：本轮 32 条，待归类 7 条 + 用户 star 未归类 2 条 ----
    # 硬件设计与 EDA（HDL IP、开源 PDK、FPGA 网络平台均不在关键词表）
    "alexforencich/verilog-ethernet": "硬件设计与 EDA",   # Verilog 以太网 MAC/PHY 组件集
    "corundum/corundum": "硬件设计与 EDA",                # FPGA 100G 网卡与在网计算平台
    "openecos-projects/icsprout55-pdk": "硬件设计与 EDA",  # 55nm CMOS 开源 PDK
    # 嵌入式与单片机（引导器 / 显示编辑工具）
    "Limine-Bootloader/Limine": "嵌入式与单片机",          # 多协议引导加载器（BIOS+UEFI）
    "koosoli/ESPHomeDesigner": "嵌入式与单片机",           # ESPHome 显示屏可视化编辑器
    # 飞控与无人机（地面站，描述未含命中词）
    "MishkaRogachev/JAGCS": "飞控与无人机",                # Qt/QML 开源地面站
    # 电磁仿真与超表面（超透镜逆设计，描述未含命中词）
    "demroz/pinn-ms": "电磁仿真与超表面",                  # PINN 无数据超透镜逆设计
    # 开发工具与系统资源（用户的 star，与两个核心领域无关）
    "ellermister/wechat-clean": "开发工具与系统资源",       # 安卓微信存储清理工具
    "read-x/refactoring-ui-zh": "开发工具与系统资源",       # 《Refactoring UI》中文翻译 + PDF→MD 工具链
    # ---- 2026-10-05：本轮 47 条，待归类 20 条 + 关键词误判 2 条 ----
    # 硬件设计与 EDA（ASIC 实现流程 / HDL 工程工具 / 烧录器均不在关键词表）
    "The-OpenROAD-Project/OpenLane": "硬件设计与 EDA",  # 自动化 RTL→GDSII 流程
    "librelane/librelane": "硬件设计与 EDA",             # OpenLane 继任者（流程框架）
    "mflowgen/mflowgen": "硬件设计与 EDA",               # 模块化 ASIC/FPGA 流程生成器
    "pulp-platform/croc": "硬件设计与 EDA",              # 教学用 SoC（RTL→物理设计）
    "tomek-o/CH341A-tool": "硬件设计与 EDA",             # CH341A EEPROM/FLASH 烧录工具
    "ngspice/ngspice": "硬件设计与 EDA",                 # SPICE 电路仿真内核（"仿真" 被电磁规则误吃）
    # 飞控与无人机（气动 / RTK 接入 / 桨驱硬件与描述未含命中词）
    "techwinder/flow5": "飞控与无人机",                  # XFLR5 第七代，翼型/机翼气动分析
    "egekonuk/ExBEMT--An-Extended-Blade-Element-Momentum-Theory-Solver": "飞控与无人机",  # 桨叶 BEMT 求解
    "HKUST-Aerial-Robotics/ublox_driver": "飞控与无人机",  # ZED-F9P RTK 的 ROS 驱动
    "Zubax/newtdrive_nd500_34v": "飞控与无人机",          # 500W 一体化桨驱开源硬件
    # 电磁仿真与超表面（散射严格解 / 光子 FEM / S 参数工具）
    "bsumlin/PyMieScatt": "电磁仿真与超表面",             # Mie 正/逆求解
    "lavakyan/mstm-spectrum": "电磁仿真与超表面",         # 多球 T 矩阵（MSTM）
    "deltaeecs/MoM_AllinOne.jl": "电磁仿真与超表面",      # MoM + MLFMA
    "HelgeGehring/femwell": "电磁仿真与超表面",           # 光子波导 FEM 模式求解
    "Nubis-Communications/SignalIntegrity": "电磁仿真与超表面",  # S 参数 / 眼图 / 通道分析
    # 无线通信与感知（毫米波生命体征与 CSI 感知平台，描述未含命中词）
    "phish-tech/mmWave-Heartbeat-Dataset-Preprocessing-Toolbox-": "无线通信与感知",  # 77GHz 呼吸心跳数据与预处理
    "Rc-W024/VS_DATASET": "无线通信与感知",               # 120GHz 生命体征数据集
    "tientruongminh/rf-worldpose": "无线通信与感知",       # ESP32-S3 CSI 感知平台（被嵌入式规则先吃）
    # 嵌入式与单片机（RTOS 中间件 / MISRA 检查）
    "micro-ROS/micro_ros_setup": "嵌入式与单片机",        # micro-ROS 固件构建工具
    "rettichschnidi/clang-tidy-misra": "嵌入式与单片机",  # MISRA C/C++ 合规检查
    # AI 模型与视觉（投机解码全栈）
    "deepseek-ai/DeepSpec": "AI 模型与视觉",              # 投机解码训练与评测
    # 开发工具与系统资源（与两个核心领域无关，走工具类别）
    "thingsboard/thingsboard": "开发工具与系统资源",      # 物联网平台（用户的 star，非研究方向）
    # ---- 2026-10-04：本轮 37 条，待归类 / 误判 10 条 ----
    # 硬件设计与 EDA（HDL IP 与开源硅路线，关键词表未覆盖）
    "hdl-util/hdmi": "硬件设计与 EDA",                 # 纯 Verilog HDMI 收发器
    "pConst/basic_verilog": "硬件设计与 EDA",           # 可综合 Verilog/SV 模块集
    "rejunity/z80-open-silicon": "硬件设计与 EDA",      # OpenROAD/TinyTapeout 开源流片 Z80
    "gnomeria/usbtree": "硬件设计与 EDA",               # USB 拓扑可视化/枚举工具
    # 电磁仿真与超表面（光子逆设计挑战赛，描述未含命中词）
    "google/ceviche-challenges": "电磁仿真与超表面",     # 有源光子逆设计评测集
    # 无线通信与感知（毫米波点云人体重建，与 mPose3D 同口径）
    "DandongExpress/PPPR": "无线通信与感知",            # 毫米波点云人体重建
    # AI 模型与视觉（红外小目标检测）
    "YuChuang1205/PAL": "AI 模型与视觉",                # 红外小目标渐进式主动学习
    "lartpang/PyIRSTDMetrics": "AI 模型与视觉",         # 红外小目标检测统一评测指标
    # 开发工具与系统资源（与两个核心领域无关，走工具类别）
    "andyhuo520/MacCheck": "开发工具与系统资源",         # Mac 硬件检测报告工具
    "rerun-io/examples-monorepo": "开发工具与系统资源",  # Rerun 多模态可视化示例集
    # ---- 2026-10-03：本轮 34 条，规则误判 / 待归类风险 22 条 ----
    # 飞控与无人机（电调固件谱系 + 集群/空中操作仿真；"仿真" 关键词会被电磁规则先吃掉）
    "bitdump/BLHeli": "飞控与无人机",                            # 8 位 AVR 电调固件基线
    "sim-/tgy": "飞控与无人机",                                  # ATmega 8 位电调开源固件（谱系起点）
    "AlkaMotors/AM32-MultiRotor-ESC-firmware": "飞控与无人机",   # 32 位 STM32 数字电调固件
    "learnsyslab/safe-control-gym": "飞控与无人机",              # 四旋翼/车辆安全控制仿真基准
    "ambench/ambench": "飞控与无人机",                           # 空中操作基准（描述含"仿真"会误入电磁）
    "srl-ethz/osprey": "飞控与无人机",                           # 软体空中操作平台
    # 硬件设计与 EDA（HDL 工具链 / 加速器 / 形式化验证均不在关键词表）
    "ghdl/ghdl": "硬件设计与 EDA",                               # VHDL 仿真器（"仿真" 被电磁规则误吃）
    "chipsalliance/verible": "硬件设计与 EDA",                    # SystemVerilog linter/formatter/LS
    "pulp-platform/axi": "硬件设计与 EDA",                        # AXI4 可综合 IP + VIP
    "clash-lang/clash-compiler": "硬件设计与 EDA",                # Haskell→VHDL/Verilog 编译器
    "a2307588073-arch/zynq-yolov3-tiny-accelerator": "硬件设计与 EDA",  # Zynq INT8 视觉加速器（"yolo" 会误入 AI 视觉）
    "Verilean/hesper": "硬件设计与 EDA",                          # Lean 4 可验证 GPU 编程（同 ship-your-interpreter 口径）
    "Verified-zkEVM/riscv-zkvm": "硬件设计与 EDA",                # Sail RISC-V → Lean 形式化模型
    "Green-bms/SmartBMS": "硬件设计与 EDA",                       # 开源 BMS 硬件（同 bms-c1 口径）
    # 嵌入式与单片机
    "libusb/hidapi": "嵌入式与单片机",                            # USB HID 主机侧库（规则未命中落待归类）
    "CANopenNode/CANopenNode": "嵌入式与单片机",                  # CANopen 应用层协议栈（规则未命中）
    # 电磁仿真与超表面
    "RedBlight/EFVIE-MoM": "电磁仿真与超表面",                    # 体积分方程 + 矩量法（有耗介质体散射）
    "jmakitalo/for90-mom2": "电磁仿真与超表面",                   # Fortran 矩量法积分算子
    "xiumingzhang/photonic-bandgap-comsol-matlab": "电磁仿真与超表面",  # COMSOL 脚本化计算光子晶体带隙
    "ntotorica/SMP_Passivity_Enforcement": "电磁仿真与超表面",    # S 参数无源性强制
    # 无线通信与感知（"esp32" 会先被嵌入式规则吃掉，本项目属 CSI 采集链）
    "RikeshMMM/ESP32-CSI-Python-Parser": "无线通信与感知",        # ESP-IDF CSI 数据解析
    "MoWiNG-Lab/CSI-Pi": "无线通信与感知",                        # 多块 ESP32 同步 CSI 采集平台
    # ---- 2026-10-02：本轮 36 条，规则误判 / 待归类风险 19 条 ----
    # 电磁仿真与超表面（准静态提取、非结构网格、严格解、形式化验证均不在关键词表）
    "ediloren/FastHenry2": "电磁仿真与超表面",                  # PEEC 电感提取求解器
    "ediloren/FastCap2": "电磁仿真与超表面",                    # BEM 电容提取求解器
    "AMReX-Microelectronics/artemis": "电磁仿真与超表面",        # AMR 时域电动力学 + 漂移扩散
    "fancompute/legume": "电磁仿真与超表面",                     # 光子晶体板导模展开（GME）
    "wsshin/fd3d": "电磁仿真与超表面",                           # 迭代 FDFD Maxwell 求解器
    "OpenSEMBA/dgtd": "电磁仿真与超表面",                        # DGTD 间断伽辽金时域求解器
    "lanyonai/MaxwellEquations": "电磁仿真与超表面",             # Lean 4 形式化验证 Maxwell 求解器
    "johnaparker/miepy": "电磁仿真与超表面",                     # 多粒子 Mie 严格解（颗粒簇散射/吸收）
    # 硬件设计与 EDA（"仿真" 关键词会先被电磁规则吃掉；编译器/验证框架不在关键词表）
    "cocotb/cocotb": "硬件设计与 EDA",                          # Python 协同仿真验证框架
    "MikePopoloski/slang": "硬件设计与 EDA",                    # SystemVerilog 编译器与语言服务
    "SpinalHDL/SpinalHDL": "硬件设计与 EDA",                    # Scala HDL
    "zeroasiccorp/switchboard": "硬件设计与 EDA",                # RTL 仿真-仿真器通信框架
    "LibreSolar/bms-c1": "硬件设计与 EDA",                      # 16S/100A 开源 BMS 硬件
    "conol-ai/openmicrokbd": "硬件设计与 EDA",                   # CoHDL 写的宏键盘 PCB + Rust 固件
    # 飞控与无人机
    "olliw42/mLRS": "飞控与无人机",                             # LoRa 遥控/遥测链路（ELRS 之外第二套）
    "generalroboticslab/SonicFly": "飞控与无人机",               # 气动声学相对感知（论文配套代码）
    "uzh-rpg/high_mpc": "飞控与无人机",                          # MPC 敏捷飞行策略搜索（规则未命中落待归类）
    # 无线通信与感知
    "aqibsaeed/Human-Activity-Recognition-using-CNN": "无线通信与感知",  # IMU HAR 一维 CNN 基线
    # AI 模型与视觉
    "wdhudiekou/UMF-CMGR": "AI 模型与视觉",                     # 未配准红外-可见光融合（同 MSRS 口径）
    # AI Agent 与 LLM 工具链
    "gokeshenzhen/TraceWeave": "AI Agent 与 LLM 工具链",         # RTL 调试 MCP 服务器（描述含"仿真"会误入电磁）
    # ---- 2026-10-01：本轮 34 条，6 条落待归类 + 4 条规则误判 ----
    # 嵌入式与单片机
    "windowsair/elaphureLink": "嵌入式与单片机",              # CMSIS-DAP 网络调试服务器（Keil 远程调试）
    "cederom/LibSWD": "嵌入式与单片机",                       # SWD 时序实现库
    "piersfinlayson/airfrog": "嵌入式与单片机",               # 微型无线 ARM 调试 / 编程协处理器
    # 硬件设计与 EDA
    "exeex/edge-cores": "硬件设计与 EDA",                     # Verilog AI 加速器 IP 集（描述为英文，规则未命中）
    "bodsvei/2D-systolic-array": "硬件设计与 EDA",            # 可参数化 2D 脉动阵列 RTL 生成器
    "BasisResearch/ship-your-interpreter": "硬件设计与 EDA",  # Lean 4 形式化 RISC-V ISA 模型与验证
    "senolgulgonul/verisim": "硬件设计与 EDA",                # HDL 仿真器（simulation 关键词被电磁规则误吃，同 iverilog 口径）
    # 飞控与无人机
    "byuflowlab/FLOWUnsteady": "飞控与无人机",                # 多旋翼相互作用气动与声学求解器（VPM）
    "StephenCarlson/MiniHawk-VTOL": "飞控与无人机",           # 3D 打印三旋翼 / 固定翼混合 VTOL 整机
    "robustini/eXploraVTOL": "飞控与无人机",                  # 尾座式 VTOL 整机（规则误判入无线通信）
    # AI 模型与视觉
    "xingchenzhang/VIFB": "AI 模型与视觉",                    # 红外-可见光融合基准（同 LLVIP / TarDAL 口径）
    "jiayi-ma/FusionGAN": "AI 模型与视觉",                    # GAN 红外-可见光融合经典实现
    "Linfeng-Tang/MSRS": "AI 模型与视觉",                     # 多光谱道路场景配准数据与融合
    "Linfeng-Tang/SeAFusion": "AI 模型与视觉",                # 语义感知红外-可见光融合
    "bakhtiyorjondadajonov/fall-detection-vison": "AI 模型与视觉",  # 视觉侧跌倒检测（同 falldetection_openpifpaf 口径）
    # ---- 2026-09-30：本轮 31 条，6 条落待归类 + 2 条规则误判 ----
    # 硬件设计与 EDA
    "enjoy-digital/litex": "硬件设计与 EDA",                    # Python 生成 FPGA/SoC 框架（fpga 不在关键词表）
    "ucb-substrate/substrate2": "硬件设计与 EDA",                # 版图设计自动化（版图不在关键词表）
    "EthanLowenthal/GDS-Lens-Vscode": "硬件设计与 EDA",          # GDSII/OASIS 版图查看器
    "matsvandamme/fishball7020-fpga-devkit": "硬件设计与 EDA",   # Zynq-7020 FPGA 开发套件
    # 电磁仿真与超表面
    "UNIC-Lab/RadioDiff": "电磁仿真与超表面",                    # 无线电地图扩散模型生成（传播建模）
    # AI Agent 与 LLM 工具链
    "kvcache-ai/Mooncake": "AI Agent 与 LLM 工具链",            # 以 KVCache 为中心的推理服务平台
    "bytedance/deer-flow": "AI Agent 与 LLM 工具链",            # 长程 SuperAgent；描述含 cascade，子串 "cad" 误中硬件规则
    # 知识管理与笔记
    "firecrawl/anydoc": "知识管理与笔记",                        # 文档（Word/PDF/EPUB…）转 Markdown（star 抓取带入的遗留待归类）
    # ---- 2026-09-29：本轮 29 条，6 条落待归类 + 1 条规则未覆盖（quadcopter 不在关键词表） ----
    # 嵌入式与单片机
    "riktw/RP2350B_BellsNWhistles": "嵌入式与单片机",          # RP2350B 自制板（描述为英文，规则未命中）
    "AidenShaw2020/frank-386-waveshare-pi-zero": "嵌入式与单片机",  # Tiny386 x86 模拟器移植到 RP2350
    "UKTailwind/PicoMite": "嵌入式与单片机",                    # MMBasic 固件（RP2040/RP2350）
    # 硬件设计与 EDA
    "javi-ivaj/cps3-fpga": "硬件设计与 EDA",                    # MiSTer CPS3 核心（同 SegaXBoard 口径）
    # 飞控与无人机
    "ostenjap/LLM-Agent-generated-Quadcopter-Prop": "飞控与无人机",  # 四旋翼螺旋桨设计；规则表只有 quadrotor 无 quadcopter（同 QuadCopter-NN-Adapt-MPC 口径）
    # 开发工具与系统资源
    "microsoft/WindowsDeveloperConfig": "开发工具与系统资源",   # Windows 开发机环境配置脚本
    "Xelckis/qr-server": "开发工具与系统资源",                  # 自建二维码服务
    # ---- 2026-09-28：待归类清零 + 规则误判校正（19 条待归类含 09-27 遗留 10 条） ----
    # 电磁仿真与超表面
    "wsshin/maxwellfdfd": "电磁仿真与超表面",            # MATLAB FDFD 麦克斯韦求解器
    "GKIAN/LAC-GRTM": "电磁仿真与超表面",                 # 分层介质广义反射/透射系数法
    "sergeykhbr/riscv_vhdl": "嵌入式与单片机",            # RTL 含 simulation 关键词被电磁规则误吃，实为 RISC-V SoC
    # 飞控与无人机
    "stephendade/Rpanion-server": "飞控与无人机",         # MAVLink 载机伴飞计算机网页配置器
    "BanaanKiamanesh/QuadCopter-NN-Adapt-MPC": "飞控与无人机",
    # 嵌入式与单片机
    "nicho810/XIAO-PowerBread": "嵌入式与单片机",         # Seeed XIAO 生态开源硬件
    "engneer-hamachan/area512": "嵌入式与单片机",         # M5Stack Cardputer 自包含开发环境
    "oyama/pico-neural-amp-modeler-demo": "嵌入式与单片机",  # RP2350 实时 TinyML 音频
    "jettify/uf-crsf": "嵌入式与单片机",                  # no_std Rust CRSF 协议库（同 CRSFforArduino 口径）
    # 硬件设计与 EDA
    "raspberrypi/debugprobe": "硬件设计与 EDA",           # RP2040 SWD/JTAG 调试探针固件
    "92es/Thermal-Camera-Redux": "硬件设计与 EDA",        # 热像仪取数 App（同 PyThermalCamera 口径）
    "OneB1ank/pcileech-as02-3p": "硬件设计与 EDA",        # FPGA 移植工程
    "dpks2003/pio-ftdi": "硬件设计与 EDA",                # RP2040 PIO 实现的 JTAG 适配器
    "serjster/neowon": "硬件设计与 EDA",                  # 示波器上位机（仪器工具）
    "lorenzozanizz/ir-synth": "硬件设计与 EDA",           # 热像数据合成插件（采集侧工具）
    # AI 模型与视觉
    "RollingPlain/IVIF_ZOO": "AI 模型与视觉",             # 红外-可见光融合算法集合
    "Linfeng-Tang/VIF-Benchmark": "AI 模型与视觉",        # 融合算法基准
    "hanfeny7/world-pose-fall-intelligence": "AI 模型与视觉",  # 视觉跌倒检测（同 falldetection 口径）
    "HaiyanggJiang/PhyFusion": "AI 模型与视觉",           # 红外-可见光融合网络
    # 开发工具与系统资源
    "qingjian-team/qingjian": "开发工具与系统资源",        # Rust 桌面拼音输入法
    # ---- 2026-09-26：本轮 48 条逐条显式归类（免规则串味；飞控/GNSS/仪器/agent-skill 四类最易误判） ----
    # 飞控与无人机
    "sergiovirahonda/cortex": "飞控与无人机",                       # 自研飞控固件（ESP32-S3 + DShot/ELRS）
    "OpenDrone-hw/OpenFC-Lite-Mini": "飞控与无人机",                 # 开源飞控硬件（RP2354A，OSHWA）
    "dbloemhard/ESP32_Transmitter_for_ELRS": "飞控与无人机",         # ELRS 遥控发射机
    "wbhinton/ELRS-Mobile": "飞控与无人机",                          # ELRS 接收机刷写/配置
    "stephendade/mavlinklinktester": "飞控与无人机",                 # MAVLink 链路质量测试
    "PteroLabsAI/PteroSim-UAV-Simulator": "飞控与无人机",            # 无人机飞行仿真
    "yidrone/AstraDroneOpen": "飞控与无人机",                        # 开源无人机整机
    "sverk-tech/sverk-ros2": "飞控与无人机",                         # 无人机 ROS 2 软件栈
    "alebal123bal/luckfox_UAV_detection": "飞控与无人机",            # RV1106 反无人机视觉检测
    # 无线通信与感知（GNSS/UWB/CSI 归此类，遵循 rtkbase、GREAT-PVT 先例）
    "anandbobba/ros2_uwb_plugin": "无线通信与感知",                  # ROS 2 UWB 定位与误差建模
    "ultrawidelock/ultrawidelock": "无线通信与感知",                 # Aliro 门锁 + UWB 测距固件
    "chocochip119/wifi-csi-project": "无线通信与感知",               # WiFi CSI 感知整链
    "inuex35/tightly-coupled-gnss-imu-fgo": "无线通信与感知",        # GTSAM 因子图 GNSS/IMU 紧耦合
    "wwz-research/RTK-GNSS": "无线通信与感知",                       # RTK GNSS 研究代码
    "hmd83/ESP_RTK_ROVER": "无线通信与感知",                         # 蓝牙 RTK 流动站
    # 电磁仿真与超表面
    "hyoseokp/TorchFDTD": "电磁仿真与超表面",                        # 可微 FDTD 求解器
    # 硬件设计与 EDA（含测量仪器，遵循 smuview、OpenScope-2C53T 先例）
    "Hanqaqa/Easyduino": "硬件设计与 EDA",                           # KiCad 开源开发板集
    "LilithSemi/aegis": "硬件设计与 EDA",                            # 全栈开源 FPGA
    "Chanchaldhiman/CANviz": "硬件设计与 EDA",                       # CAN 总线分析仪
    "jvanderberg/kicad_jlcimport": "硬件设计与 EDA",                 # KiCad 元件库导入插件
    "amd/mini-isp": "硬件设计与 EDA",                                # 开源 ISP Verilog
    "Seeed-Studio/kicad-mcp-server": "硬件设计与 EDA",               # KiCad MCP 服务器
    "lcapossio/fpgacapZero": "硬件设计与 EDA",                       # FPGA 逻辑分析核
    "YiHok/FPGABuilder": "硬件设计与 EDA",                           # FPGA 构建工具链
    "Kitjesen/Vectorfoc": "硬件设计与 EDA",                          # STM32 FOC 电机控制板
    "oaslananka/kicad-mcp-pro": "硬件设计与 EDA",                    # KiCad MCP 服务器（DFM）
    "paul356/KiCad-AI-Assistant": "硬件设计与 EDA",                  # KiCad LLM 助手插件
    "Zane456/PCB-Agent-Teams": "硬件设计与 EDA",                     # 多 agent PCB 流水线
    "theohg/PD240W": "硬件设计与 EDA",                               # USB-C PD 可调电源（仪器）
    "T76-org/drpd": "硬件设计与 EDA",                                # USB-PD 分析仪（仪器）
    "rolandnsharp/terminal-oscilloscope": "硬件设计与 EDA",          # 终端示波器（仪器）
    # 嵌入式与单片机
    "21cncstudio/project_aura": "嵌入式与单片机",                    # ESP32-S3 空气质量站
    "espkvm/espkvm": "嵌入式与单片机",                               # ESP32-P4 IP-KVM
    "jrowny/p4kvm": "嵌入式与单片机",                                # ESP32-P4 IP-KVM（PoC）
    "torvalds/ScrollWheel": "嵌入式与单片机",                        # RP2350 旋钮
    "infinition/waveshare-watch-rs": "嵌入式与单片机",               # ESP32-S3 手表 Rust 固件
    "amcchord/M5Tab-Macintosh": "嵌入式与单片机",                    # ESP32-P4 上的 68k Mac 模拟器
    "rh1tech/frank-os": "嵌入式与单片机",                            # RP2350 桌面系统
    "rh1tech/frank-386": "嵌入式与单片机",                           # RP2350 i386 模拟器
    "fliperama86/pico_hdmi": "嵌入式与单片机",                       # RP2350 HSTX HDMI 输出
    "bqy12346/Fall-Detection": "嵌入式与单片机",                     # STM32 摔倒检测
    # AI Agent 与 LLM 工具链
    "anthropics/claudes-c-compiler": "AI Agent 与 LLM 工具链",       # agent 生成的 C 编译器
    "jetpax/pycoclaw": "AI Agent 与 LLM 工具链",                     # MCU 上的 agent 框架
    "LeoKemp223/llm2lvgl": "AI Agent 与 LLM 工具链",                 # LLM 生成 LVGL 界面
    "beriberikix/zephyr-agent-skills": "AI Agent 与 LLM 工具链",     # Zephyr agent 技能注册表
    "XZhaoSudo/stm32debug-skill": "AI Agent 与 LLM 工具链",          # STM32 调试技能包
    # AI 模型与视觉（红外-可见光融合，遵循 LLVIP/MMIF-CDDFuse 先例）
    "bociic/FusionRegister": "AI 模型与视觉",                        # 融合前配准（CVPR 2026）
    "ALKA-Wind/EVAFusion": "AI 模型与视觉",                          # 人类评价驱动的融合（CVPR 2026）
    # ---- 2026-09-25（star 列表）：description/topics/language 全空，规则无法判定 ----
    "cytstudiooo/cytstudio": "嵌入式与单片机",                    # 嵌入式开发 IDE（Cortex-M/FreeRTOS/CMSIS-Pack/J-Link + AI agent）
    # ---- 2026-09-25：逐条显式归类（免规则串味；仪器/融合/RTK 三类易误判） ----
    "AndersOnLin4/cst-mcp": "电磁仿真与超表面",                  # CST Studio 的 MCP 服务器（吸波体单元胞自动化）
    "hongwei1-c/RF-AIagent": "电磁仿真与超表面",                  # HFSS 自动化 agent（射频设计）
    "OpenLithoHub/DiffNano": "电磁仿真与超表面",                  # 可微纳米光子学/超表面逆设计
    "Nishandhini0311/Patch-Antenna-with-Metamaterial-Superstrate": "电磁仿真与超表面",  # openEMS 超材料覆层算例
    "knarfS/smuview": "硬件设计与 EDA",                          # 仪器上位机（sigrok 前端）
    "abduznik/instrumation": "硬件设计与 EDA",                    # RF 测试台 HAL（仪器类）
    "DavidClawson/OpenScope-2C53T": "硬件设计与 EDA",             # 示波器逆向与固件开发（仪器类）
    "wagiminator/CH32X035-USB-PD-Tester": "硬件设计与 EDA",       # USB PD 协议测试设备
    "vicharak-in/shrike": "硬件设计与 EDA",                       # MCU+FPGA 开发板（HDL 先例归 EDA）
    "0xShug0/audio.cpp": "AI 模型与视觉",                         # 音频推理引擎（同 llamafile/ds4 先例）
    "QwenAudio/SenseVoice": "AI 模型与视觉",                      # 端侧 ASR/情感识别模型
    "bupt-ai-cz/LLVIP": "AI 模型与视觉",                          # 可见光-红外配对数据集
    "Zhaozixiang1228/MMIF-CDDFuse": "AI 模型与视觉",              # 红外-可见光融合（CVPR23）
    "JinyuanLiu-CV/TarDAL": "AI 模型与视觉",                      # 红外-可见光融合+检测（CVPR22）
    "hli1221/imagefusion_densefuse": "AI 模型与视觉",             # DenseFuse 图像融合
    "Stefal/rtkbase": "无线通信与感知",                           # 自建 GNSS 基准站
    "GREAT-WHU/GREAT-PVT": "无线通信与感知",                      # 精密定位/导航软件
    "rsasaki0109/gnssplusplus-library": "无线通信与感知",          # C++20 GNSS 工具箱
    "Circuit-Digest/MLX90640-Thermal-Camera": "嵌入式与单片机",    # MLX90640 热像仪（同 PiThermalCam 先例）
    "PeterkoCZ91/esphome-wifi-csi": "嵌入式与单片机",             # ESPHome CSI 组件
    "x1958075990h-pixel/RuView_Radar_Lite": "嵌入式与单片机",      # ESP32 CSI 感知 DSP
    "esp-cpp/espp": "嵌入式与单片机",                             # ESP32 C++ 组件库
    "TheMaxMur/RS-Key": "嵌入式与单片机",                         # RP2350 硬件 passkey 固件
    "STMicroelectronics/stm32ai-modelzoo": "嵌入式与单片机",       # STM32 AI 模型库
    "gavinlyonsrepo/LCR_meter": "嵌入式与单片机",                  # Arduino 自制 LCR 表
    "Den41k92/crsf-link-tester": "飞控与无人机",                   # CRSF/ELRS 链路测试仪
    "HGSAFD8162/Expresslrs-Ghost-RX": "飞控与无人机",              # ELRS 被动遥测嗅探接收机
    "agamrossen/VolAnti": "飞控与无人机",                          # 声学无人机侦测
    "Ha22yX/Mother-Ship-Docking-Drone-System": "飞控与无人机",      # 双机对接相对定位
    "alireza787b/px4xplane": "飞控与无人机",                      # PX4 ↔ X-Plane 仿真桥

    # ---- 2026-09-23：规则未命中或误判（description 信息量不足 / 关键词串味） ----
    "zed-industries/zed": "开发工具与系统资源",            # 代码编辑器（star 列表新增）
    "mozilla-ai/llamafile": "AI 模型与视觉",              # 单文件分发的大模型推理（LLM in one file）
    "antirez/ds4": "AI 模型与视觉",                       # DeepSeek 4 Flash/PRO 本地推理引擎（C，Metal/CUDA/ROCm）
    "baidu-baige/sglang-kunlun": "AI 模型与视觉",          # SGLang 的昆仑 XPU 硬件插件
    "mmm1712/edge-ai-object-tracking-camera": "AI 模型与视觉",  # 本地边缘 AI 云台跟踪相机
    "sekigon-gonnoc/Pico-PIO-USB": "嵌入式与单片机",        # RP2040/RP2350 PIO 实现 USB 主机/设备
    "wiredopposite/OGX-Mini": "嵌入式与单片机",            # RP2040 USB 手柄模拟固件
    "Jana-Marie/Otter-Iron-PRO": "嵌入式与单片机",         # USB-PD 焊接台（与 AxxSolder 同类）
    "Mazin-O3/cpm-neo": "嵌入式与单片机",                  # C 实现的 CP/M 风格 OS
    "puddingstudio/MiSTerFin": "嵌入式与单片机",           # MiSTer FPGA 平台上的 Jellyfin 客户端
    "Mr-Mika/M-Gauge": "嵌入式与单片机",                   # CAN 总线数字仪表盘
    "SAM0-0/ATHER-OBD-READER": "嵌入式与单片机",           # 电动两轮 BMS CAN 读取器
    "CSS-Electronics/can-bus-reverse-engineering-skills": "嵌入式与单片机",  # CAN 逆向技能集（按领域归类，同 pcb-skill 先例）
    "kathoc/brickboy-dmg-fpgacore": "硬件设计与 EDA",      # Analogue Pocket openFPGA 核心（Verilog）
    "elerac/polanalyser": "电磁仿真与超表面",              # 偏振图像分析（Stokes/Mueller）
    "ecrc/bemfmm": "电磁仿真与超表面",                     # FMM 加速边界积分波散射求解器
    "eleweiz/Solving-full-wave-nonlinear-inverse-scattering-problems-with-back-propagation-scheme": "电磁仿真与超表面",  # 全波非线性逆散射
    "Rouf0x/splatfpv": "飞控与无人机",                     # 浏览器内 FPV 穿越机模拟器
    "ReconGrunt/FlipDeFlock": "无线通信与感知",            # Flipper Zero + ESP32 监控设备探测
    "Pouya-Mansournia/ros2-zero-to-robot": "飞控与无人机",  # ROS 2 机器人实战（误命中 book → 知识管理）
    "Pouya-Mansournia/warehouse-amr-ros2": "飞控与无人机",  # 多机器人 AMR 集群仿真（误命中 simulation → 电磁）
    "JackJu-HIT/SCAN-Planner-Pure-ROS2": "飞控与无人机",    # 轨迹优化器（ROS 2 精简版）
    "xiaoqi371317/SCAN-Planner-Ros2": "飞控与无人机",       # 轨迹优化器（Humble 适配版）
    "gepa-ai/gepa": "AI Agent 与 LLM 工具链",          # 提示词/代码反射式优化框架
    "twelvesec/PwnPad": "硬件设计与 EDA",                # 硬件攻防实验平台（自制 PCB）
    "optiland/optiland": "电磁仿真与超表面",              # 光学设计/可微光线追迹仿真库
    "tbs-trappy/source_one": "飞控与无人机",              # 开源 FPV 机架（结构件）
    "SweiryDev/MicroCNN-TangNano20k": "硬件设计与 EDA",   # Tang Nano 20K 上的 FPGA CNN 加速器
    "CardputerZero/Template": "嵌入式与单片机",           # Cardputer 模板工程（ESP32-S3）
    "sorinbotirla/Raspberry-Pi-FLIR-Lepton-Thermal-Imaging-Camera": "嵌入式与单片机",  # 树莓派 + FLIR Lepton 自制热像仪
    "skywalker1905/thermal-camera-viewer": "AI 模型与视觉",      # 热像仪桌面查看器 + 虚拟摄像头驱动
    "fbreitwieser/thermal-camera-android": "AI 模型与视觉",      # 安卓端热像取图与显示

    # ---- 2026-09-24：规则未命中（description 缺关键词），人工归入 ----
    "orneryd/NornicDB": "AI Agent 与 LLM 工具链",            # 图+向量混合存储底座（agent 记忆层）
    "ExpressLRS/ExpressLRS-Configurator": "飞控与无人机",      # ELRS 遥控链路配置与固件烧录
    "ExpressLRS/Backpack": "飞控与无人机",                    # ELRS 背包固件（遥控/图传共享链路）
    "AlessioMorale/crsf_parser": "飞控与无人机",              # CRSF 协议帧解析库（ELRS 链路）
    "ysoldak/HeadTracker": "飞控与无人机",                    # FPV 云台无线头部追踪器
    "Marxlp/pyFlightAnalysis": "飞控与无人机",                # 飞行日志可视化分析
    "alemidev/scope-tui": "硬件设计与 EDA",                   # 终端示波器/频谱仪（仪器类）
    "jp3141/Vector-Network-Analyzer": "硬件设计与 EDA",        # 示波器+信号源拼装的矢量网络分析仪
    "ckflight/RF_SIGNAL_GENERATOR_HARDWARE": "硬件设计与 EDA",  # 射频信号发生器开源硬件
    "lmcapacho/FPGALab": "硬件设计与 EDA",                     # 交互式虚拟 FPGA 实验台（Verilator）
    "apolkosnik/AP68040": "硬件设计与 EDA",                    # 类 MC68040 Verilog 软核 CPU
    "SanjayKumaran2805/8X8-Sequential-Multiplier-Using-Verilog": "硬件设计与 EDA",  # 时序乘法器 RTL-to-GDSII 流程
    "wigig-tools/isac-plm": "电磁仿真与超表面",                # 802.11ay/bf 通感一体物理层模型（MATLAB）
    "zhaolin820/stars-enabled-integrated-sensing-and-communications": "电磁仿真与超表面",  # RIS/STARS + ISAC 复现
    "dmcmahill/wcalc": "电磁仿真与超表面",                     # 传输线/滤波器命令行计算器（射频）
    "Prokuon/term512": "嵌入式与单片机",                       # Cardputer ADV 键盘终端扩展套件（ESP32）
    "halbeshuhn/Cardputer-WebRadio": "嵌入式与单片机",          # Cardputer 网络收音机固件
    "freewili/wilibsp": "嵌入式与单片机",                      # FreeWili 2（RP2350B）板级支持包
    "austintgriffith/picowallet": "嵌入式与单片机",             # Pico 2 W 硬件钱包（ATECC608）
    "the-can-opener/CAN-Opener-Hardware": "嵌入式与单片机",      # 低成本 CAN 总线嗅探硬件
    "InfraRecon7/IR275K": "AI 模型与视觉",                     # 遥感红外多帧超分辨基准数据集

    # ---- 2026-09-21：规则未命中（description 缺关键词），人工归入 ----
    "ElectronicCats/faultycat": "硬件设计与 EDA",  # 手动收录：全名与 desc 无硬件设计关键词
    "machmind-dev/drone-swarm-challenge-2026": "飞控与无人机",  # 手动收录：规则本命中 drone，显式固定
    "langchain-ai/rag-from-scratch": "AI Agent 与 LLM 工具链",
    "Serial-Studio/Serial-Studio": "嵌入式与单片机",
    "skiars/SerialTool": "嵌入式与单片机",
    "cantools/cantools": "嵌入式与单片机",
    "MatthewKuKanich/CAN_Commander": "嵌入式与单片机",
    "ecubus/EcuBus-Pro": "嵌入式与单片机",
    "KevinOConnor/can2040": "嵌入式与单片机",
    "CaringCaribou/caringcaribou": "嵌入式与单片机",
    "alainiamburg/sniffROM": "嵌入式与单片机",
    "cn0xroot/IFDA": "嵌入式与单片机",
    "drandyhaas/HaasoscopePro": "嵌入式与单片机",
    "cnlohr/fx3fun": "嵌入式与单片机",
    "XmanAZC/gd32c103_ab": "嵌入式与单片机",
    "enjoy-digital/litescope": "硬件设计与 EDA",
    "betaflight/betaflight-tx-lua-scripts": "飞控与无人机",
    "Plasmatree/PID-Analyzer": "飞控与无人机",
    "burakcan/MeshCore-mishmesh": "无线通信与感知",
    "hasarieddeen/TeraMIMO": "无线通信与感知",
    "MrLiuWinter/Reconfigurable-Intelligent-Surface-aided-secure-wireless-communication": "无线通信与感知",
    "mychele/toward-e2e-6g-terahertz-networks": "无线通信与感知",
    "Yuhang-Chen-TWC/DSE-SSE-demo": "无线通信与感知",
    "tak-wong/THz-AutoEncoder": "无线通信与感知",
    "danielflanigan/resonator": "电磁仿真与超表面",
    "interfas24/RAAnalysis-py": "电磁仿真与超表面",
    "udaykdk/pixelant": "电磁仿真与超表面",
    "OpenResearchInstitute/Arcanum": "电磁仿真与超表面",
    "YaleTHz/nelly": "电磁仿真与超表面",
    "dodge-research-group/thztools": "电磁仿真与超表面",
    "dodge-research-group/thz-tds-mle": "电磁仿真与超表面",
    "puls-lab/phoeniks": "电磁仿真与超表面",
    "OnderT/XoFTR": "AI 模型与视觉",
    "QiaoLiuHit/LSOTB-TIR": "AI 模型与视觉",
    "QiaoLiuHit/PTB-TIR_Evaluation_toolkit": "AI 模型与视觉",
    "RPM-Robotics-Lab/sRGB-TIR": "AI 模型与视觉",
    "HyeonJaeGil/fieldscale": "AI 模型与视觉",
    "s-du/Thermogram": "AI 模型与视觉",
    "rl-tools/rl-tools": "AI 模型与视觉",
    "Helldez/BigMoeOnEdge": "AI 模型与视觉",
    # ---- 2026-09-20：规则未命中 / 命中顺序错位，人工归入 ----
    "opencv/opencv": "AI 模型与视觉",
    "opendatalab/MinerU": "AI Agent 与 LLM 工具链",
    "colbymchenry/codegraph": "AI Agent 与 LLM 工具链",
    "lyogavin/airllm": "AI 模型与视觉",
    "maxritter/diy-thermocam": "嵌入式与单片机",
    "Tencent/wave-mcp": "硬件设计与 EDA",
    "amoslee2026/Babel": "硬件设计与 EDA",
    "gokeshenzhen/awesome-formal-verification-skill": "硬件设计与 EDA",
    "RuihongY/axi-compliance-skill": "硬件设计与 EDA",
    "estlit/SemiconductorSchool-Labs": "硬件设计与 EDA",
    "lucaong/nerves_thermal_camera": "嵌入式与单片机",
    "mlxljz/TWMM": "AI 模型与视觉",
    "browser-use/jev-ultrafast": "AI Agent 与 LLM 工具链",
    # ---- 2026-09-19：规则未命中（description 信息量不足 / 命中顺序错位），人工归入 ----
    "DroidPlanner/Tower": "飞控与无人机",
    "OpenATS/OpenATS": "飞控与无人机",
    "mathiasvr/bluejay": "飞控与无人机",
    "neoxic/ESCape32": "飞控与无人机",
    "doesthings/FreeFCC": "飞控与无人机",
    "MohammadAdib/ELRS-433": "飞控与无人机",
    "yjwong1999/Twin-TD3": "电磁仿真与超表面",
    "cactus-compute/needle": "嵌入式与单片机",
    "makerspet/oomwoo": "嵌入式与单片机",
    "vedderb/bldc": "嵌入式与单片机",
    "Neroued/ninfer": "嵌入式与单片机",
    "HarryR/z80ai": "嵌入式与单片机",
    "WangXuan95/FPGA-FOC": "嵌入式与单片机",
    "EFeru/bldc-motor-control-FOC": "嵌入式与单片机",
    "ZhuYanzhen1/miniFOC": "嵌入式与单片机",
    "verilator/verilator": "硬件设计与 EDA",
    "steveicarus/iverilog": "硬件设计与 EDA",
    "chipsalliance/chisel": "硬件设计与 EDA",
    "adam-maj/tiny-gpu": "硬件设计与 EDA",
    "MichaelGrupp/evo": "无线通信与感知",
    "introlab/rtabmap": "无线通信与感知",
    "Open-X-Humanoid/BICMap": "无线通信与感知",
    "Panasonic-Advanced-Technology/q3dweb": "无线通信与感知",
    "magicbug/Cloudlog": "无线通信与感知",
    "ggml-org/llama.cpp": "AI 模型与视觉",
    "PaddlePaddle/PaddleOCR": "AI 模型与视觉",
    # ---- 2026-09-18：规则未命中，人工归入 ----
    "google/skywater-pdk": "硬件设计与 EDA",
    "The-OpenROAD-Project/OpenROAD": "硬件设计与 EDA",
    "fguzman82/gateGPT": "嵌入式与单片机",
    "chenyuliu577-cyber/jyd-rv32i-fpga-core": "嵌入式与单片机",
    "OpenXiangShan/XiangShanLab": "嵌入式与单片机",
    "sakilxo/riscv32i-core": "嵌入式与单片机",
    "InfTape/tang-nano-20k-snn": "嵌入式与单片机",
    "kazunori279/xls32-fpga-synth": "嵌入式与单片机",
    "pavlov-net/hub75-studio": "嵌入式与单片机",
    "therealdreg/umsakazo": "电磁仿真与超表面",
    "DABIAN-afk/microstrip-studio": "电磁仿真与超表面",
    "AkitaEngineering/MeshSwarm": "无线通信与感知",
    "Galaxywalk/Wave2Body": "无线通信与感知",
    # ---- 2026-09-17：GitHub description 为空/无信息量，必须先映射再收录 ----
    "mit-han-lab/tinyml": "嵌入式与单片机",
    "AwaisShah75/Real-Time-Person-Elderly-Fall-Detection-System": "AI 模型与视觉",
    "ewine-project/UWB-localization": "无线通信与感知",
    "OpenHD/OpenHD": "飞控与无人机",
    # ---- 2026-09-17：规则未命中，人工归入 ----
    "ExpressLRS/ExpressLRS": "飞控与无人机",
    "iNavFlight/inav": "飞控与无人机",
    "makeecat/Peng": "飞控与无人机",
    "dgatf/msrc": "飞控与无人机",
    "ExpressLRS/ElrsTelemWidget": "飞控与无人机",
    "gusmanb/logicanalyzer": "硬件设计与 EDA",
    "fhdm-dev/scoppy": "硬件设计与 EDA",
    "OpenHantek/OpenHantek6022": "硬件设计与 EDA",
    "dotcypress/ula": "硬件设计与 EDA",
    "wuxx/nanoDLA": "硬件设计与 EDA",
    "nominal-io/instro": "硬件设计与 EDA",
    "xaxaxa-dev/vna": "硬件设计与 EDA",
    "jankae/VNA": "硬件设计与 EDA",
    "balmerdx/BalmerDX_VNA": "硬件设计与 EDA",
    "scott-guthridge/libvna": "硬件设计与 EDA",
    "qrp73/NanoVNA-MATLAB": "硬件设计与 EDA",
    "toammann/Multilayer_SMA2Microstrip": "电磁仿真与超表面",
    "guohuayan/WSR_maximization_for_RIS_system": "电磁仿真与超表面",
    "jimrains/OpenRIS": "电磁仿真与超表面",
    "petotamas/pyArgus": "无线通信与感知",
    "rookiepeng/beamscope": "无线通信与感知",
    "rookiepeng/arraybeam": "无线通信与感知",
    "upnalab/SonicSurface": "硬件设计与 EDA",
    "DingdongD/TDMA-MIMO": "无线通信与感知",
    "advoard/advoard_localization": "无线通信与感知",
    "groupgets/GetThermal": "硬件设计与 EDA",
    "tomshaffner/PiThermalCam": "嵌入式与单片机",
    "MagnusThome/RejsaRubberTrac": "硬件设计与 EDA",
    "Eximius-Labs/fusion-embedding": "AI 模型与视觉",
    "JJN123/Fall-Detection": "AI 模型与视觉",
    "senguptaa/mmpose": "AI 模型与视觉",
    "eternity4719/HowToLiveBetter": "知识管理与笔记",
    "ArduPilot/ardupilot": "飞控与无人机",
    "bitcraze/crazyflie-firmware": "飞控与无人机",
    "ZJU-FAST-Lab/ego-planner-swarm": "飞控与无人机",
    "LGQWakkk/Quadrotor-F405": "飞控与无人机",
    "golaced/Oldx_fly_controller": "飞控与无人机",
    "pingyun001/LimeRC": "飞控与无人机",
    "SwiftWing001/swiftwing-simulation": "飞控与无人机",
    "swarm-subnet/Langostino": "飞控与无人机",
    "DroneBridge/ESP32": "飞控与无人机",
    "mavlink/MAVSDK": "飞控与无人机",
    "simonp0420/PSSFSS.jl": "电磁仿真与超表面",
    "gems-uff/pypofacets": "电磁仿真与超表面",
    "RedBlight/RaytrAMP": "电磁仿真与超表面",
    "thliebig/openEMS": "电磁仿真与超表面",
    "huobuilds/quadfs_flight_controller": "飞控与无人机",
    "chadaewoon/virtual-fpv-flight-connector": "飞控与无人机",
    "YutongChenVictor/NPU-E2E": "硬件设计与 EDA",
    "haruto89610/rtl-nic": "硬件设计与 EDA",
    "cwu766485-ctrl/LumenRV32": "嵌入式与单片机",
    "jedarden-org/whofi": "无线通信与感知",
    "hardcoreerik/OrcSDR": "无线通信与感知",
    "ivmech/pitfusion": "AI 模型与视觉",
    "pikasTech/PikaPython": "嵌入式与单片机",
    "m6c7l/pymmw": "无线通信与感知",
    "tomojitakasu/RTKLIB": "无线通信与感知",
    "SlimeVR/SlimeVR-Server": "无线通信与感知",
    "libc0607/rtl88x2eu-20230815": "无线通信与感知",
    "jelin-sh/VOFA-Protocol-Driver": "嵌入式与单片机",
    "nanomsg/nng": "开发工具与系统资源",
    "zephyrproject-rtos/zephyr": "嵌入式与单片机",
    "lvgl/lvgl": "嵌入式与单片机",
    "lvgl/lv_micropython": "嵌入式与单片机",
    "openmv/openmv": "嵌入式与单片机",
    "toitlang/toit": "嵌入式与单片机",
    "renode/renode": "嵌入式与单片机",
    "uTensor/uTensor": "嵌入式与单片机",
    "brian-smith-github/ch32v003_stt": "嵌入式与单片机",
    "sipeed/M0sense_BL702_example": "嵌入式与单片机",
    "bouffalolab/bouffalo_sdk": "嵌入式与单片机",
    "github0null/eide": "嵌入式与单片机",
    "Adancurusul/embedded-debugger-mcp": "嵌入式与单片机",
    "agentic-hil/agentic-hil": "嵌入式与单片机",
    "captainluzik/oh-my-embedded": "嵌入式与单片机",
    "pyrite-project/pyrite-ide": "嵌入式与单片机",
    "RT-Thread-Studio/sdk-bsp-ra8p1-titan-board": "嵌入式与单片机",
    "openedv/development_board_ATK-DLRK3588B": "嵌入式与单片机",
    "EIC-UESTC/aCoral": "嵌入式与单片机",
    "april/tinygo": "嵌入式与单片机",
    "American-Embedded/kistack": "硬件设计与 EDA",
    "mixelpixx/KiCAD-MCP-Server": "硬件设计与 EDA",
    "oaslananka/kicad-mcp-pro": "硬件设计与 EDA",
    "aklofas/kicad-happy": "硬件设计与 EDA",
    "atopile/atopile": "硬件设计与 EDA",
    "HakanSeven12/OpenCADStudio": "硬件设计与 EDA",
    "Open-Cascade-SAS/OCCT": "硬件设计与 EDA",
    "earthtojake/text-to-cad": "硬件设计与 EDA",
    "easyeda/easyeda-simulation-engine": "硬件设计与 EDA",
    "mercedes-benz/ardep": "硬件设计与 EDA",
    "zrrraa/X-Laser": "硬件设计与 EDA",
    "sl4v3k/Shapr3d_crack": "硬件设计与 EDA",
    "612SOG/Homebrew_parts": "硬件设计与 EDA",
    "rossant/awesome-math": "知识管理与笔记",
    "521xueweihan/HelloGitHub": "开发工具与系统资源",
    "Gonzalo-D-Sales/obsidian-velocity": "知识管理与笔记",
    "obsidian-pkm-vault/awesome-obsidian-vault": "知识管理与笔记",
    "Mintplex-Labs/anything-llm": "知识管理与笔记",
    "joeseesun/qiaomu-anything-to-notebooklm": "知识管理与笔记",
    "Graphify-Labs/graphify": "知识管理与笔记",
    "Egonex-AI/Understand-Anything": "知识管理与笔记",
    "HKUDS/DeepTutor": "知识管理与笔记",
    "bojieli/ai-agent-book": "知识管理与笔记",
    "hahhforest/pi-textbook": "知识管理与笔记",
    "buchidonggua/dg-ai-notes": "知识管理与笔记",
    "hangli-hl/AI-Articles": "知识管理与笔记",
    "rohitg00/ai-engineering-from-scratch": "知识管理与笔记",
    "byoungd/up": "知识管理与笔记",
    "K-RL/RiceBook": "知识管理与笔记",
    "pavel-kirienko/ragrag": "知识管理与笔记",
    "xianyu110/awesome-openclaw-tutorial": "AI Agent 与 LLM 工具链",
    "VoltAgent/awesome-agent-skills": "AI Agent 与 LLM 工具链",
    "multica-ai/andrej-karpathy-skills": "AI Agent 与 LLM 工具链",
    "mattpocock/skills": "AI Agent 与 LLM 工具链",
    "emilkowalski/skills": "AI Agent 与 LLM 工具链",
    "obra/superpowers": "AI Agent 与 LLM 工具链",
    "Yuan1z0825/nature-skills": "AI Agent 与 LLM 工具链",
    "skillsgate/skillsgate": "AI Agent 与 LLM 工具链",
    "zjunlp/SkillNet": "AI Agent 与 LLM 工具链",
    "affaan-m/ECC": "AI Agent 与 LLM 工具链",
    "msitarzewski/agency-agents": "AI Agent 与 LLM 工具链",
    "DietrichGebert/ponytail": "AI Agent 与 LLM 工具链",
    "lazypay/Archscribe": "AI Agent 与 LLM 工具链",
    "pbakaus/impeccable": "AI Agent 与 LLM 工具链",
    "nextlevelbuilder/ui-ux-pro-max-skill": "AI Agent 与 LLM 工具链",
    "Tiger3807861189/J-Space-Cognition-Suite-V3.7": "AI Agent 与 LLM 工具链",
    "zhaoxuya520/reverse-skill": "AI Agent 与 LLM 工具链",
    "duty1g/x64dbg-mcp-server": "AI Agent 与 LLM 工具链",
    "shinpr/mcp-image": "AI Agent 与 LLM 工具链",
    "techmanual-ai/lablink-mcp": "AI Agent 与 LLM 工具链",
    "realchendahuang/pi-config": "AI Agent 与 LLM 工具链",
    "modem-dev/hunk": "AI Agent 与 LLM 工具链",
    "Opencode-DCP/opencode-dynamic-context-pruning": "AI Agent 与 LLM 工具链",
    "github/spec-kit": "AI Agent 与 LLM 工具链",
    "openchamber/openchamber": "AI Agent 与 LLM 工具链",
    "nyc-software/qm": "AI Agent 与 LLM 工具链",
    "can1357/oh-my-pi": "AI Agent 与 LLM 工具链",
    "earendil-works/pi": "AI Agent 与 LLM 工具链",
    "hahhforest/pi": "AI Agent 与 LLM 工具链",
    "code-yeongyu/oh-my-openagent": "AI Agent 与 LLM 工具链",
    "anomalyco/opencode": "AI Agent 与 LLM 工具链",
    "openclaw/openclaw": "AI Agent 与 LLM 工具链",
    "cline/cline": "AI Agent 与 LLM 工具链",
    "QwenLM/qwen-code": "AI Agent 与 LLM 工具链",
    "HumanLayer/12-factor-agents": "AI Agent 与 LLM 工具链",
    "langchain-ai/langgraph": "AI Agent 与 LLM 工具链",
    "langchain-ai/open_deep_research": "AI Agent 与 LLM 工具链",
    "stablyai/orca": "AI Agent 与 LLM 工具链",
    "cloudflare/computer": "AI Agent 与 LLM 工具链",
    "mediar-ai/terminator": "AI Agent 与 LLM 工具链",
    "lightpanda-io/browser": "AI Agent 与 LLM 工具链",
    "h4ckf0r0day/obscura": "AI Agent 与 LLM 工具链",
    "D4Vinci/Scrapling": "AI Agent 与 LLM 工具链",
    "virattt/dexter": "AI Agent 与 LLM 工具链",
    "JrCx7scC/claude-code-source": "AI Agent 与 LLM 工具链",
    "jingyaogong/minimind": "AI 模型与视觉",
    "MakazhanAlpamys/Soup": "AI 模型与视觉",
    "superlinked/sie": "AI 模型与视觉",
    "Michael-A-Kuykendall/shimmy": "AI 模型与视觉",
    "apple-aiml-research/ml-sharp": "AI 模型与视觉",
    "IDEA-Research/Grounded-Segment-Anything": "AI 模型与视觉",
    "PufferAI/PufferLib": "AI 模型与视觉",
    "PaddlePaddle/PaddleSlim": "AI 模型与视觉",
    "Kyant0/AndroidLiquidGlass": "开发工具与系统资源",
    "swaggyliu/FlatWorld": "AI 模型与视觉",
    "Taiizor/Sucrose": "开发工具与系统资源",
    "Nutlope/logocreator": "开发工具与系统资源",
    "subframe7536/maple-font": "开发工具与系统资源",
    "TakWolf/ark-pixel-font": "开发工具与系统资源",
    "iDvel/rime-ice": "开发工具与系统资源",
    "scriptscat/scriptcat": "开发工具与系统资源",
    "DustinBrett/daedalOS": "开发工具与系统资源",
    "playcanvas/engine": "开发工具与系统资源",
    "apple/container": "开发工具与系统资源",
    "AcademySoftwareFoundation/rez": "开发工具与系统资源",
    "public-apis/public-apis": "开发工具与系统资源",
    "Free-TV/IPTV": "开发工具与系统资源",
    "vbskycn/iptv": "开发工具与系统资源",
    "MoonTechLab/LunaTV": "开发工具与系统资源",
    "hafrey1/LunaTV-config": "开发工具与系统资源",
    "hmjz100/LinkSwift": "开发工具与系统资源",
    "garinasset/leak-check": "开发工具与系统资源",
    "firecrawl/pdf-inspector": "开发工具与系统资源",
    "opendataloader-project/opendataloader-pdf": "开发工具与系统资源",
    "rossant/awesome-math2": "知识管理与笔记",
    "Hazy019/Hazy019": "开发工具与系统资源",
    "Hazy019/hazy-readme-cards": "开发工具与系统资源",
    "hongquan-prog/usbipd": "开发工具与系统资源",
    "Water-Melon/Melon": "开发工具与系统资源",
    "ap//tinygo": "嵌入式与单片机",
    "tinygo-org/tinygo": "嵌入式与单片机",
    "78/xiaozhi-esp32": "嵌入式与单片机",
    "k2-fsa/sherpa-onnx": "AI 模型与视觉",
    "mit-pdos/xv6-riscv": "开发工具与系统资源",
    "zephyrproject-rtos/zephyr ": "嵌入式与单片机",
    "american-embedded/kistack": "硬件设计与 EDA",
    # 热点推荐项目的校正
    "lightorigins/LightNav-0": "飞控与无人机",
    "modm-io/modm": "嵌入式与单片机",
    "zer011b/fdtd3d": "电磁仿真与超表面",
    "korvin011/CSTMWS-Matlab-Interface": "电磁仿真与超表面",
    "kaankvrck/Cst-Py-Api": "电磁仿真与超表面",
    "flexcompute/tidy3d": "电磁仿真与超表面",
    "hzzg0727/Metasurface-Design": "电磁仿真与超表面",
    "youxch/Inverse-design-of-metasurfaces": "电磁仿真与超表面",
    "loganwilliams/thermografree": "硬件设计与 EDA",
    "HUYATIEO/silk-fpga": "硬件设计与 EDA",
    "Eriemon/verilog-generator": "硬件设计与 EDA",
    "Kevincoooool/OpenMV_PCB": "硬件设计与 EDA",
    "nathanfarlow/univac-1219-riscv": "开发工具与系统资源",
    "jonathanmuller/esp-ppb": "无线通信与感知",
    "renesas-rdk/rzv2h_drone_px4": "飞控与无人机",
    "Fratres-X-AI/JamBoy": "飞控与无人机",
    "piecol/LEVIA-H7": "飞控与无人机",
    "raylanlin/smarttune-cli": "飞控与无人机",
    "kavishka-dot/vulcan-os": "嵌入式与单片机",
    "lalitshankarch/rvcore": "嵌入式与单片机",
    "karagure/rvkit": "嵌入式与单片机",
    "tenstorrent/rv_tester": "嵌入式与单片机",
    "stlink-org/stlink": "嵌入式与单片机",
    "lvgl/lv_esp_idf": "嵌入式与单片机",
    # 2026-09-16 热点推荐项目校正（规则未命中，逐个指定）
    "HKUST-Aerial-Robotics/Fast-Planner": "飞控与无人机",
    "amaranth-lang/amaranth": "硬件设计与 EDA",
    "SystemRDL/PeakRDL": "硬件设计与 EDA",
    "pico-coder/sigrok-pico": "嵌入式与单片机",
    "lxydiy/LiThermal": "硬件设计与 EDA",
    "OpenThermal/libseek-thermal": "硬件设计与 EDA",
    "leswright1977/PyThermalCamera": "硬件设计与 EDA",
    "LeoDJ/P2Pro-Viewer": "硬件设计与 EDA",
    "LJMUAstroecology/flirpy": "硬件设计与 EDA",
    "Clothooo/lvt2calib": "硬件设计与 EDA",
    "SalahAssana/5G-SCG": "无线通信与感知",
    "KylinC/mmVital-Signs": "无线通信与感知",
    "edwin-pan/uDoppler-Classification": "无线通信与感知",
    "FanJunqiao/M4Human": "无线通信与感知",
    "cliansang/positioning-algorithms-for-uwb-matlab": "无线通信与感知",
    "matthuszagh/pyems": "电磁仿真与超表面",
    "Shallot-2009/Ketupa": "电磁仿真与超表面",
    "profdc9/ModularTuner": "电磁仿真与超表面",
    "Beate-Suy-Zhang/EvoFuse": "AI 模型与视觉",
    "Scientist888-star/GDAFusion": "AI 模型与视觉",
    "henki-robotics/robotics_essentials_ros2": "飞控与无人机",
    "bluerobotics/cockpit": "飞控与无人机",
    "espressif/vscode-esp-idf-extension": "嵌入式与单片机",
    "PicoPlus-devel/pico-bootLoader": "嵌入式与单片机",
    # 硬件设计与 EDA（Vivado 实现后设计的查看器；无 description 关键词命中，原落「待归类」）
    "rardino/fpga-design-implview": "硬件设计与 EDA",
    # 嵌入式与单片机（开发板外设的 QEMU 数字孪生 + 与真硅差分校验，属固件测试工具；原被「仿真」误判进电磁）
    "Clifford-Swartz/peripheral-pretender": "嵌入式与单片机",
    # ---- 2026-11-10：本轮 20 条，待归类 5 条 ----
    # 硬件设计与 EDA（FPGA 整机复刻：AT&T UNIX PC 3B1 做成 MiSTer 核心）
    "hrvach/unixpc": "硬件设计与 EDA",
    # 硬件设计与 EDA（FPGA 综合→布局布线→时序→LVS→比特流 的图形化流程串接）
    "jrrk2/synthgui": "硬件设计与 EDA",
    # 硬件设计与 EDA（正点原子 DM40 万用表的开源固件汉化，仪器固件口径）
    "xingyan4117-sketch/OpenDM40-Chinese": "硬件设计与 EDA",
    # 硬件设计与 EDA（USB 红外热像仪查看器；热像类历史口径同 libseek-thermal/flirpy）
    "Cyclotronic/OpenRMH-IRCAM": "硬件设计与 EDA",
    # 嵌入式与单片机（RP2040 Zero 给变砖 MIDI 控制器救砖，RP2040 固件口径）
    "GoodPerson42/FM1-Unbricking-For-Dummies": "嵌入式与单片机",
    # ---- 2026-11-12：本轮 20 条，待归类 2 条 ----
    # 硬件设计与 EDA（正点原子 DM40 万用表/示波器/信号发生器的开源固件与工具链，与 OpenDM40-Chinese 同口径）
    "opendm40/opendm40": "硬件设计与 EDA",
    # 嵌入式与单片机（开发板硬件/编程参考：引脚、固件接口、扩展板、天线）
    "463N7/Cerberus-Dev-Board": "嵌入式与单片机",
    # ---- 2026-11-15：本轮 20 条，待归类 1 条 + 3 条规则误判 ----
    # 无线通信与感知（GNU Radio 4 的可视化 Studio，与 gnuradio/gnuradio 同口径）
    "gnuradio/gnuradio4-studio": "无线通信与感知",
    # 飞控与无人机（LiDAR-IMU 里程计 + 重定位，与 genz-lio/Naro/dual_lidar 同口径；误命中「仿真」进 EDA）
    "mozihe/z-localization": "飞控与无人机",
    # 飞控与无人机（双目视觉-惯性 SLAM，机器人定位口径，与 genz-lio/wsl 同类）
    "hyulin472-dotcom/yolopoint11-vins-slam": "飞控与无人机",
    # 嵌入式与单片机（FOC 驱动板 + 减速器的执行器硬件/固件，与 simplefoc/cdfoc/FOC-Servo 同口径）
    "KoshiroRobot/KRC-Actuator": "嵌入式与单片机",
    # 开发工具与系统资源（在非苹果 ARM64 硬件上经 UEFI 跑 iOS/macOS，与 xv6-riscv/apple-container 同桶）
    "UniXNU/UniXNU": "开发工具与系统资源",
    "gnimaijil11/UniXNU-sheng-build": "开发工具与系统资源",
    # ---- 2026-11-16：本轮 20 条，待归类 5 条 + 3 条规则误判 ----
    # 飞控与无人机（人形机器人运动控制基础模型/全身跟踪策略，机器人控制口径，与 KRC-Actuator/z-localization 同桶）
    "Roboparty/P-BFM": "飞控与无人机",
    "Cartwhl/cartwheel-control": "飞控与无人机",
    # 飞控与无人机（LiDAR 定位与跟踪，与 z-localization/yolopoint11 同口径；简介含「SLAM」易被 AI 规则抢走）
    "fuxingyin/scan2mesh": "飞控与无人机",
    # 无线通信与感知（业余无线电虚拟收发机软件，射频通信口径）
    "AlyThawne/hamsphere-desktop": "无线通信与感知",
    # 硬件设计与 EDA（tinySA/NanoVNA 上位机/仪器工具，与 opendm40/Hot-Wand 同口径）
    "imsaiguy/TinySA-NanoVNA-for-Windows": "硬件设计与 EDA",
    # 飞控与无人机（LiDAR 世界模型，属定位/感知而非电磁仿真；误命中「仿真」进电磁桶）
    "nv-tlabs/lidarverse": "飞控与无人机",
    # 飞控与无人机（LiDAR-惯性-视觉里程计与雷达-视觉-惯性 SLAM，机器人定位口径；历史上被 AI 规则抢走）
    "Huashuijingying/SA-LIVO-Reimpl": "飞控与无人机",
    "hanjun815/RAGNAROK": "飞控与无人机",
    # 嵌入式与单片机（2026-11-20：仪器固件/电子纸固件/调试探针/热像相机，均按「MCU 固件 + 器件」口径；
    # 与 EEVblog/121GW-Multimeter-Firmware-RE、Circuit-Digest/MLX90640-Thermal-Camera 同格）
    "kralonur/kws-x1-standalone-rs": "嵌入式与单片机",
    "viticci/muse-pocket": "嵌入式与单片机",
    "wegooo-cell/read-pico-reader": "嵌入式与单片机",
    "UnicornLZY/nrf52840-wireless-dap": "嵌入式与单片机",
    "jrdntnnr/AuraCam": "嵌入式与单片机",
    # ---- 2026-11-22：本轮 20 条，待归类 2 条 ----
    # 嵌入式与单片机（机器人执行器 FOC 电机驱动板 + 固件，驱动/电机口径）
    "cyberbeast0829/robot_mc": "嵌入式与单片机",
    # 硬件设计与 EDA（Xilinx 7 系列 GT 收发机眼图扫描，FPGA/HDL 口径）
    "tanerkolcak/DRP-Eye-Scan": "硬件设计与 EDA",
    # ---- 2026-11-23：本轮 18 条，待归类 8 条 + 误归类 3 条 ----
    # 嵌入式与单片机（电子纸/墨水屏整机与应用、路由器固件、CYD 驱动、逻辑分析仪上位机口径）
    "askfanxiaojun/epd-ai-quota-display": "嵌入式与单片机",
    "Mupceet/EssentialReader": "嵌入式与单片机",
    "wiwiwei/ink-nfc-lab": "嵌入式与单片机",
    "AirLongDian/Legado-Ink": "嵌入式与单片机",
    "kanoqwq/u30pro_openwrt": "嵌入式与单片机",
    "mgwalkerjr95/logic-boole-16": "嵌入式与单片机",
    "kemomi/TARS-chat": "嵌入式与单片机",
    # 无线通信与感知（业余无线电 APRS / 点名记录 / 火腿教程，射频口径）
    "dariondong/APRSLocus": "无线通信与感知",
    "Mazha0309/CallsignRollLog": "无线通信与感知",
    "LNC0831/crac-ham-guide": "无线通信与感知",
    # 硬件设计与 EDA（乐器 microSD 扩展小板，板级配件口径）
    "jvitkauskas/m-card": "硬件设计与 EDA",
    # ---- 2026-11-24：本轮 19 条，待归类 4 条 + star 同步 1 条 ----
    # 硬件设计与 EDA（SystemVerilog 参数化 ALU，Verilator 验证 + Yosys 综合，HDL 口径）
    "FLASHICON/parameterized-8-bit-alu": "硬件设计与 EDA",
    # 嵌入式与单片机（Supercon 2026 胸牌的 ESP-IDF badge OS，整机固件口径）
    "yigitabi5444/supercon26-badge-os": "嵌入式与单片机",
    # 嵌入式与单片机（Pico + 屏幕 + 安全芯片的 DIY 硬件钱包，嵌入式硬件口径）
    "clawdbotatg/wedgie-dev": "嵌入式与单片机",
    # 嵌入式与单片机（Pico 电压毛刺（VFI）固件补丁与台架工具，硬件调试口径）
    "darkmaniac7/cmp170hx-8gb-vfi-tools": "嵌入式与单片机",
    # 嵌入式与单片机（电子纸作品集/相框类应用，与其它电子纸件同口径）
    "respectevery01/inkfolio": "嵌入式与单片机",
    # ---- 2026-11-25：本轮 20 条，预判待归类/口径校正 ----
    # 无线通信与感知（ESP8266/ESP32 上的 AM/FM/SSB 收发，射频电台口径）
    "kaboom748/ESP-AnalogRadio": "无线通信与感知",
    # 无线通信与感知（IC-705 业余无线电固件研究，CW/SSTV 收发，火腿口径）
    "BI1BIF/IC-705-Firmware": "无线通信与感知",
    # 硬件设计与 EDA（SystemVerilog UART IP 核，Yosys 综合，HDL 口径）
    "FLASHICON/uart-tx-rx-communication-ip": "硬件设计与 EDA",
    # 嵌入式与单片机（华为四色 NFC 墨水屏刷图工具，与其它电子纸件同口径）
    "3dhaoxinren/miaomo": "嵌入式与单片机",
    # 嵌入式与单片机（华为四色墨水屏本地阅读器，与其它电子纸件同口径）
    "pjk2336/huawei-eink-reader": "嵌入式与单片机",
    # 飞控与无人机（大疆 Agras T100 农业无人机 Mid-360 LiDAR 驱动，机载感知口径；本轮 star 同步带入）
    "AkiyamaYukina/mid360_agras_t100_lidar_driver": "飞控与无人机",
    # 无线通信与感知（WiFi CSI 人体感知雷达，无线感知口径优先于嵌入式）
    "joelewis012/CSIght": "无线通信与感知",
    # 嵌入式与单片机（M5Stack StackChan 机器人整机固件；简介含「语音」被误判进 AI 模型与视觉）
    "miantiao-me/giligili": "嵌入式与单片机",
    # 嵌入式与单片机（拓竹 AMS 的 RFID 读写工具；简介含「识别」被误判进 AI 模型与视觉）
    "Aleitao2/bambu-ams-rfid": "嵌入式与单片机",
    # 2026-11-27：中文/缩写简介未命中规则或误命中（microduck_ros2 被 simulation 抓到电磁）
    "WilliamChen55/rfid-nfc-toolkit": "无线通信与感知",
    "FLASHICON/programmable-timer-and-interrupt-controller": "硬件设计与 EDA",
    "FLASHICON/amba-apb4-gpio-timer-subsystem": "硬件设计与 EDA",
    "FLASHICON/synchronous-fifo-ip": "硬件设计与 EDA",
    "SaraFanzee/Verilog-IDE": "硬件设计与 EDA",
    "Arjunros/microduck_ros2": "飞控与无人机",
    "be2rlab/ACCORD": "飞控与无人机",
    "ASIG-X/RESPLE2": "飞控与无人机",
    # 2026-11-28：本轮 20 条，待归类 1 条 + 规则误判 1 条（「Tang」+「仿真」被电磁规则抓走）
    # 硬件设计与 EDA（Sipeed Tang Nano/Primer 的入门 FPGA IDE：Verilog/SystemVerilog 综合仿真，HDL 工具链口径）
    "atmarachchige0081/Tang-FPGA-Studio": "硬件设计与 EDA",
    # 嵌入式与单片机（电子纸墨水屏硬件设计 + 驱动代码，与其它电子纸件同口径）
    "MineralNaCl/InkLark-E-Paper": "嵌入式与单片机",
    # 2026-11-29：待归类 2 条（电子纸件）+ 规则误判 2 条
    # 嵌入式与单片机（彩色电子纸波形 LUT 逆向 + 驱动工具，电子纸口径）
    "jonasniesner/epaper-lut-research": "嵌入式与单片机",
    # 嵌入式与单片机（墨水屏日历相框整机，电子纸口径）
    "XiaoCuan030117/remote-album": "嵌入式与单片机",
    # 嵌入式与单片机（OB-12 合成器的 F2MC-16LX 单片机 + TMS57070 DSP 硬件级仿真，非电磁仿真）
    "Tuth/ob12-emu": "嵌入式与单片机",
    # AI 模型与视觉（SfM / 多视图几何三维重建，视觉件而非嵌入式）
    "openMVG/openmvg-rs": "AI 模型与视觉",
    # 2026-11-30：待归类 9 条（本轮 8 条 + 同日 star 带入的 KiCad 自动布线器 1 条）
    # 硬件设计与 EDA（KiCad 9/10 的自动布线 + 元件布局器，板级设计工具口径）
    "DingoOz/TraceMaker": "硬件设计与 EDA",
    # 硬件设计与 EDA（USB 光谱仪整机：光学狭缝 + 3D 打印结构 + Qt 上位机，属仪器而非嵌入式固件）
    "lhoyer/spectral-explorer": "硬件设计与 EDA",
    # 硬件设计与 EDA（ZOYI ZT703S/ZT706S 示波器的浏览器上位机，仪器口径）
    "Fyfar/openosc-panel": "硬件设计与 EDA",
    # 硬件设计与 EDA（RV32E 处理器核的 FPGA + sky130 ASIC 双实现，数字设计口径）
    "BekiryY/fire_core_nano": "硬件设计与 EDA",
    # 嵌入式与单片机（Windows 原生 USB HID 外设配置器：磁轴键盘/霍尔鼠标/USB DAC 参数调节）
    "pity-zxcv/device-hub": "嵌入式与单片机",
    # 嵌入式与单片机（Rockchip RKFW 固件的 SD 启动卡制作，板级工具与 T100-LiDAR 同口径）
    "TheGammaSqueeze/rockchip_sd_tool": "嵌入式与单片机",
    # 嵌入式与单片机（ROS 2 的 LiDAR-惯性 SLAM，与 T100-LiDAR 同口径）
    "RyuYamamoto/ain_slam": "嵌入式与单片机",
    # 嵌入式与单片机（树莓派 Zero 2 W + 墨水屏整机，电子纸口径）
    "rolandinhobr/tela-eink-tocando-agora": "嵌入式与单片机",
    # 无线通信与感知（Nokia FastMile 5G CPE 的频段锁定与射频参数读写）
    "dc-voltage/airtel-nokia-311nk": "无线通信与感知",
    # ---- 2026-12-01：本轮 20 条，预判/修正 9 条 ----
    # 无线通信与感知（ADS-B 航迹 + 多普勒音频做飞机被动定位，射频反问题口径）
    "1337isnot1337/DOPPLERGEIST": "无线通信与感知",
    # 无线通信与感知（螺旋桨叶片通过频率的多普勒声学定位，同上口径）
    "mjshiggins/dopplertrack": "无线通信与感知",
    # 无线通信与感知（UWB 锚点测距 + 平面定位，无线定位口径）
    "HetaoLu-Creater/uwb-localisation": "无线通信与感知",
    # 嵌入式与单片机（交叉悬臂 DIY 3D 打印机整机，打印机口径同 kiln-os）
    "vilmantasbaranauskas/n3d-crossed-cantilever-3d-printer": "嵌入式与单片机",
    # 硬件设计与 EDA（电力电子工作台：拓扑设计 + 仿真，被「仿真」误抓进电磁）
    "Open-Power-Electronics/OpenPE": "硬件设计与 EDA",
    # 嵌入式与单片机（ESP32 开发板仿真器，被「仿真」误抓进电磁仿真与超表面）
    "kodediy/kode-emu": "嵌入式与单片机",
    # 硬件设计与 EDA（教材体系结构的 SystemVerilog/VHDL 实现，被误判为知识管理）
    "reverse-distill-computer-textbooks/computer_architecture_a_quantitative_approach": "硬件设计与 EDA",
    # 硬件设计与 EDA（SKY130A 上的 SerDes 物理设计，与 fire_core_nano 同口径）
    "whitedeerpro-arch/serdes_sky130": "硬件设计与 EDA",
    # 开发工具与系统资源（ICS/OT/SCADA 网络取证 PCAP 练习集，不是硬件设计）
    "SackOfHacks/ICS-PCAP-Challenges": "开发工具与系统资源",
    # ---- 2026-12-02 ----
    # 硬件设计与 EDA（sky130 上的神经解码 ASIC 设计挑战，Verilog → LibreLane → PDK，与 serdes_sky130 同口径）
    "neat-symposium/neat-open-hardware-challenge": "硬件设计与 EDA",
    # 硬件设计与 EDA（FPGA 上的 IA-32 PC 平台，Verilog/FPGA 整机，与 fire_core_nano 同口径）
    "nand2mario/z86_pc": "硬件设计与 EDA",
    # ---- 2026-12-03 ----
    # 嵌入式与单片机（3D 打印机托盘监控，本地 MQTT，与 klipper/Prusa 生态同口径）
    "rolottr/bambu-bar": "嵌入式与单片机",
    # 嵌入式与单片机（Prusa Connect 的 Home Assistant 集成，打印生态口径）
    "prusa3d/prusa-connect-homeassistant": "嵌入式与单片机",
    # 嵌入式与单片机（Metalio E-INK4 Plus 阅读固件，与 CloudZao/Metalio-E-INK4-Plus 同口径）
    "chopper1026/mogo-e4p": "嵌入式与单片机",
    # 嵌入式与单片机（nRF52 模拟 BLE 外设，与 peripheral-pretender 同口径）
    "Jackv-makes/nRF52-PoGoPP-Emu": "嵌入式与单片机",
    # 嵌入式与单片机（Realtek PON SoC 的 U-Boot 移植，bootloader 口径）
    "lyq1996/rtl9617c-uboot": "嵌入式与单片机",
    # 嵌入式与单片机（SOEM 的 EtherCAT 主站，与 ethercat_driver_ros2 同口径）
    "NutHero/SimpleCAT-EtherCAT-MasterV1.0.0": "嵌入式与单片机",
    # 硬件设计与 EDA（手持示波表的上位机，与 Fyfar/openosc-panel 同口径）
    "fletto2/zoyi_gui": "硬件设计与 EDA",
    # 无线通信与感知（ADS-B 接收 + AR 叠加，与其它 ADS-B 接收件同口径）
    "yd1ruh/ar-dsb": "无线通信与感知",
    # ---- 2026-12-04 ----
    # 嵌入式与单片机（Modbus/serial 工业总线代理，description 无规则词会落待归类；与 Serial-Studio 同口径）
    "bertel2020/HA-Device-Proxy": "嵌入式与单片机",
    # 硬件设计与 EDA（KiCad PCB 三维热仿真，被「仿真」误进电磁仿真）
    "samerps/KiTherm": "硬件设计与 EDA",
    # 硬件设计与 EDA（MiSTer FPGA 街机核心，SystemVerilog/HDL 口径，被「仿真」误进电磁仿真）
    "decoryah/Arcade-Atomiswave_MiSTer": "硬件设计与 EDA",
    # 硬件设计与 EDA（模拟电路编译器 + 版图 PnR 引擎，EDA 口径）
    "bzr2915/clay": "硬件设计与 EDA",
}

UNCLASSIFIED = "待归类"


def _text(entry: dict) -> str:
    parts = [
        entry.get("full_name", ""),
        entry.get("description") or "",
        " ".join(entry.get("topics") or []),
        entry.get("language") or "",
    ]
    return " ".join(parts).lower()


def classify(entry: dict) -> str:
    if entry["full_name"] in OVERRIDES:
        return OVERRIDES[entry["full_name"]]
    hay = _text(entry)
    for cat in CATEGORIES:
        for kw in RULES.get(cat, []):
            if kw.lower() in hay:
                return cat
    return UNCLASSIFIED


def _norm_star(row: dict) -> dict:
    return {
        "full_name": row["full_name"],
        "url": row.get("html_url") or f"https://github.com/{row['full_name']}",
        "description": (row.get("description") or "").strip(),
        "language": row.get("language") or "",
        "stars": row.get("stars") or 0,
        "topics": row.get("topics") or [],
        "archived": bool(row.get("archived")),
        "source": "star",
        "added_at": (row.get("starred_at") or "")[:10] or date.today().isoformat(),
    }


def _norm_rec(row: dict) -> dict:
    url = row["url"].strip()
    full = url.replace("https://github.com/", "").strip("/")
    return {
        "full_name": full,
        "url": url,
        "description": (row.get("desc") or "").strip(),
        "language": "",
        "stars": row.get("stars") or 0,
        "topics": [],
        "archived": False,
        "source": "hot",
        "added_at": row.get("date") or date.today().isoformat(),
    }


def load_existing() -> dict[str, dict]:
    if REPOS.exists():
        data = json.loads(REPOS.read_text(encoding="utf-8"))
        return {r["full_name"]: r for r in data.get("repos", [])}
    return {}


def main() -> int:
    reclassify = "--reclassify" in sys.argv
    existing = load_existing()
    added_star = added_hot = 0

    stars_file = DATA / "stars_raw.json"
    if stars_file.exists():
        for line in stars_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = _norm_star(json.loads(line))
            cur = existing.get(row["full_name"])
            if cur:
                # 刷新动态字段，保留分类与人工备注
                for k in ("description", "language", "stars", "topics", "archived", "url"):
                    cur[k] = row[k]
                if reclassify and not cur.get("manual_category"):
                    cur["category"] = classify(cur)
            else:
                row["category"] = classify(row)
                row["note"] = ""
                existing[row["full_name"]] = row
                added_star += 1

    rec_file = DATA / "recommendations.jsonl"
    if rec_file.exists():
        for line in rec_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = _norm_rec(json.loads(line))
            cur = existing.get(row["full_name"])
            if cur:
                if row["stars"]:
                    cur["stars"] = row["stars"]
                if not cur.get("description"):
                    cur["description"] = row["description"]
                if reclassify and not cur.get("manual_category"):
                    cur["category"] = classify(cur)
                cur["sources"] = sorted(set(cur.get("sources", ["star"])) | {row["source"]})
                # 热点推荐过的 star 项目也记一笔来源日期
                cur.setdefault("hot_dates", [])
                if row["added_at"] not in cur["hot_dates"]:
                    cur["hot_dates"].append(row["added_at"])
            else:
                row["category"] = classify(row)
                row.setdefault("applicable", "")
                row["note"] = ""
                existing[row["full_name"]] = row
                added_hot += 1

    repos = sorted(existing.values(), key=lambda r: (CATEGORIES.index(r["category"]) if r.get("category") in CATEGORIES else 99, -r.get("stars", 0)))

    DATA.mkdir(exist_ok=True)
    REPOS.write_text(
        json.dumps({"updated_at": date.today().isoformat(), "repos": repos}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    print(f"写入 {REPOS.relative_to(ROOT)}：共 {len(repos)} 个仓库（star 新增 {added_star}，热点新增 {added_hot}）")

    if "--report" in sys.argv:
        from collections import Counter

        cnt = Counter(r["category"] for r in repos)
        print("\n分类统计：")
        for c in CATEGORIES:
            print(f"  {c}: {cnt.get(c, 0)}")
        if cnt.get(UNCLASSIFIED):
            print(f"  {UNCLASSIFIED}: {cnt[UNCLASSIFIED]}")
            for r in repos:
                if r["category"] == UNCLASSIFIED:
                    print("    -", r["full_name"], "|", r["description"][:60])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
