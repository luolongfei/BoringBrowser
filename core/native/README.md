# SOCKS5 原生认证组件

Python 驱动的进程内适配器通过可选 CPython 扩展调用此 C++17 组件。C++ 负责上游认证报文，驱动负责网络连接、超时和关闭。该适配器在本机环回地址开设临时监听端口，尚未集成进 Chromium 网络栈。

每条连接建立一个 `Socks5Auth`。发送 `kGreeting`，收齐两字节后调用 `BuildRequest`。只有代理选定用户名密码认证才会构造请求，两个字段各占 1 至 255 字节。发送 `request()` 后将两字节认证响应交给 `AcceptReply`。任一错误均应关闭连接，禁止切换到无认证或直连。内部缓冲区最多 513 字节，处理响应或销毁对象时清除已写入的内容。

[RFC 1928 第 3 节](https://www.rfc-editor.org/rfc/rfc1928.html#section-3)规定认证方式协商。[RFC 1929 第 2、3 节](https://www.rfc-editor.org/rfc/rfc1929.html#section-2)规定子协商格式并指出密码以明文传输，部署时需保护到代理的链路。不要记录请求内容。

GitHub Actions 从随包源码构建 Linux x64 扩展。打包前安装并导入 wheel，检查扩展不含构建目录或 RPATH、RUNPATH。

## 安装与回退

安装 Python 开发头文件和支持 C++17 的编译器，执行 `python -m pip install .`。在仓库外通过 `python -c 'from boringbrowser import proxy; print(proxy._native is not None)'` 查看已安装的驱动是否加载扩展。直接从未编译的源码运行时使用 Python 认证实现。

编译器不可用时可选扩展可以跳过。若要明确只安装 Python 版本，在干净的源码目录执行 `BB_PURE_PYTHON=1 python -m pip install --force-reinstall --no-deps --no-cache-dir .`。仅在扩展缺失时回退。扩展加载异常、认证方式不符或认证失败均不会重新尝试另一种认证方式。

运行 `python -m pytest -q tests/test_native.py tests/test_native_binding.py tests/test_proxy.py`。测试在临时目录用 C++17 编译器和 Python 开发头文件验证两种实现，代理使用本地合成数据，无需 Chromium 源码。
