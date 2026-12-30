# Chromium · Linux x64

[Source pins](revisions.env) · [GN arguments](args.gn) · [GitHub Actions](../.github/workflows/chromium.yml)

| Workflow input | Work |
| --- | --- |
| Neither | Inspect runner resources |
| `probe` | Compile the original C++ object, apply the [experiment](experiments/README.md), rebuild, revert and compare object hashes |
| `compile` | Build the full `chrome` target, then inspect the stable amd64 Debian package |
| Both | Verify the experiment, restore upstream defaults, then build |

Use a clean Ubuntu x64 machine, at least 100 GB free and a non-root user with sudo for build dependencies. [Upstream requirements](https://chromium.googlesource.com/chromium/src/+/main/docs/linux/build_instructions.md)

```sh
export BB_BUILD_ROOT="$PWD/core/work"
bash core/build.sh --check
bash core/build.sh --prepare
bash core/build.sh --probe
bash core/build.sh --compile
bash core/build.sh --package
```

`--prepare` applies `core/patches/*.patch` in filename order. Experiments remain opt-in. Reports go to `$BB_BUILD_ROOT/report`, candidate packages to `$BB_BUILD_ROOT/packages`. Validate launch, licensing and matching source before release.

[Cache verification](../.github/workflows/chromium-cache.yml) compiles the same C and C++ sample on two clean runners. Both must produce identical object hashes. Only this experiment disables Clang modules for ccache.
