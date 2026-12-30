# Chromium 源码试编

在独立 Ubuntu x64 构建机运行 `bash core/build.sh --check` 查看资源。准备至少 100 GB 可用空间后，运行 `BB_BUILD_ROOT=/path/to/empty bash core/build.sh`。安装系统依赖可能需要 sudo。完整编译超出 GitHub 标准托管机的资源时会如实中止，不会自动购买机器。

脚本固定 Chromium 与 depot_tools，浅检出后按文件名顺序应用 patches 下的补丁，构建完整 chrome 目标。空补丁列表用于测量基线。不要将上游基线称为自研内核。发布前另需验证可重复构建、运行时依赖、许可清单和对应源码。

参考 [Chromium Linux 构建手册](https://chromium.googlesource.com/chromium/src/+/main/docs/linux/build_instructions.md)。
