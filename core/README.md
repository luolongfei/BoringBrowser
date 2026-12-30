# Chromium · Linux x64

[Source pins](revisions.env) · [GN arguments](args.gn) · [GitHub Actions](../.github/workflows/chromium.yml)

| Workflow input | Work |
| --- | --- |
| None | Inspect runner resources |
| `plan` alone | Check the Debian target and measure how many shared objects each shard needs. The compressed report contains object names and dependency indices only. |
| `probe` | Compile the original C++ object, apply the [experiment](experiments/README.md), rebuild, revert and compare object hashes |
| `compile` | Build the full `chrome` target, then inspect the stable amd64 Debian package |
| `probe` and `compile` | Verify the experiment, restore upstream defaults, then build |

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

[Cache verification](../.github/workflows/chromium-cache.yml) compiles the same C and C++ sample on two clean runners. Both must produce identical object hashes. The [Linux sample](https://github.com/luolongfei/BoringBrowser/actions/runs/52691784560) produced 498 direct hits and identical hashes for 72 selected objects. Compilation took 186 s cold and 33 s warm, excluding setup.

[Partitioned build](../.github/workflows/chromium-parts.yml) warms shared dependencies once, then eight disjoint object sets. The final runner verifies the caches, builds `chrome` with the original dependency graph and packages the result. Only cache workflows disable Clang modules. A partial warm-up never passes for a full build.

Both workflows are manual. The partitioned build reserves 1 GB of the [default cache allowance](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#usage-limits-and-eviction-policy) and counts existing caches. Retry failed jobs while their inputs are retained.
