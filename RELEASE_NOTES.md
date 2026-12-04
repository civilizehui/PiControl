# Pi Control 0.6.3

- 所有字体在 0.6.2 当前大小基础上缩小 5%，保留小 90%、标准 100%、大 125% 三档和浏览器已有选择。
- 中英文操作教程删除版本迁移、旧字号换算和开发测试记录，只保留使用说明、截图及故障处理内容；HTML、Markdown 与图文离线包同步更新。
- Windows EXE 与 Ubuntu DEB 包含一致的当前源码资源。

验证：132 项 Python 测试、5 组 Node 检查通过；浏览器三档字号核对通过。Windows EXE 在 Wine 中完成启动、静态资源、中文数据保存、重启和退出检查，尚未在原生 Windows 桌面验收。Ubuntu 24.04 容器完成 DEB 安装、普通用户运行和卸载保留数据检查。

Windows：使用 PiControl-0.6.3-Windows-x64.exe。
Ubuntu：使用 pi-control_0.6.3_amd64.deb（Ubuntu 24.04 amd64，glibc >= 2.39）。
