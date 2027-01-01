# Chromium · Linux x64

[Source pins](revisions.env) · [GN arguments](args.gn) · [GitHub Actions](../.github/workflows/chromium.yml)

The v0.3.15 Linux x64 build keeps Chromium branding and uses the upstream shipping
configuration (`is_official_build=true`), including ThinLTO and control-flow
integrity. Developer assertions are off (`dcheck_always_on=false`) and
profile-guided optimization is on (`chrome_pgo_phase=2`).
Chromium selects the Linux LLVM profile in `chrome/build/linux.pgo.txt`.
Each clean worker downloads it over HTTPS at preparation time and verifies the
expanded file against `LINUX_PGO_SHA256`. Local build directories retain it for
reuse. Neither the portable browser nor the driver needs the profile at runtime.
When updating Chromium, check the upstream profile and update its digest together
with the revision. A missing or changed profile must stop the build. The previous
preview and its original build settings are available at `v0.3.14`.
V8's snapshot generator additionally needs the Linux Clang x64 builtins profile.
The link job checks the V8 checkout and the profile digest in
[`v8_profile.py`](ci/v8_profile.py) against the upstream version. This input is
only used by the snapshot generator, after the object shards are built.

The [benchmark build](https://github.com/luolongfei/BoringBrowser/actions/runs/53108692374)
and [driver](https://github.com/luolongfei/BoringBrowser/actions/runs/53108832412)
come from the same source commit. The [benchmark report](../docs/linux-performance.md)
compares both experimental builds with the unchanged v0.3.14 archive. Check the
digest in the [release](../docs/releases.md) you install because all builds report the same browser version.

| Workflow input | Work |
| --- | --- |
| None | Inspect runner resources |
| `plan` alone | Check the Debian target and measure how many shared objects each shard needs. The compressed report contains object names and dependency indices only. |
| `probe` | Compile the selected [experiment](experiments/README.md) (`preloading`, `image-limit` or `omnibox`), revert it and compare object hashes |
| `compile` | Build the full `chrome` target, then inspect the stable amd64 Debian package |
| `probe` and `compile` | Verify the experiment, restore upstream defaults, then build |

The omnibox probe also compiles the companion browser test. It does not link or run `browser_tests`.

Use a clean Ubuntu x64 machine, at least 100 GB free and a non-root user with sudo for build dependencies. [Upstream requirements](https://chromium.googlesource.com/chromium/src/+/main/docs/linux/build_instructions.md)

```sh
set -eu
export BB_BUILD_ROOT="$PWD/core/work"
bash core/build.sh --check
bash core/build.sh --prepare
python3 core/ci/v8_profile.py
bash core/build.sh --probe
bash core/build.sh --compile
bash core/build.sh --package
bash core/ci/record_source.sh
```

`--prepare` applies `core/patches/*.patch` in filename order. Experiments remain opt-in. Reports go to `$BB_BUILD_ROOT/report`, candidate packages to `$BB_BUILD_ROOT/packages`. Validate launch, licensing and matching source before release.

[Cache verification](../.github/workflows/chromium-cache.yml) compiles the same C and C++ sample on two clean runners. Both must produce identical object hashes. The [Linux sample](https://github.com/luolongfei/BoringBrowser/actions/runs/52691784560) produced 498 direct hits and identical hashes for 72 selected objects. Compilation took 186 s cold and 33 s warm, excluding setup.

[Partitioned build](../.github/workflows/chromium-parts.yml) warms shared dependencies, then eight disjoint sets. Objects with over 1,024 transitive object dependencies wait for the full build. On the [pinned graph](https://github.com/luolongfei/BoringBrowser/actions/runs/52707197562), replaying this split yields 1,475 shared, 45,474 parallel and 122 deferred objects. The final runner verifies all caches, builds the original `chrome` target and checks the Debian package.

Cache workflows are manual and disable Clang modules. They reserve 1 GB of the [cache allowance](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#usage-limits-and-eviction-policy). Each worker reports progress and cache hits in `report/warm.json`, retained and trimmed bytes in `report/cache.txt`. The link runner uploads `chromium-link-sample-*` after its first 72 selected objects, then reuses those outputs. Sample hits include dependencies and do not predict the full build.

Retry failed jobs while the inputs are retained. For a new dispatch on `main`, use at most one cache input from a completed main-branch run. The offline comparison branch supports a fresh build or a `link_run` from the same branch. It cannot seed release builds.

| Input | Reuse |
| --- | --- |
| `seed_run` | Import the common cache after repartitioning. Rebuild the eight shards. |
| `link_run` | Skip warm-up and link from all nine caches. Requires a matching graph and all nine reports. |

Both modes verify the source pins, compiler, flags, object list and cache digests.

For a local `image_limit` build, install `ccache` and export `BB_CACHE_BUILD=1` before preparation. Keep it set through packaging. Insert these commands after any probe has rolled back and before `--compile`.

```sh
patch=0002-image-response-limit.patch
git -C "$BB_BUILD_ROOT/src" apply "$PWD/core/experiments/$patch"
(cd core/experiments && sha256sum "$patch") > "$BB_BUILD_ROOT/report/image-limit-applied.sha256"
```

`record_source.sh` requires a fresh `packages/source` path. It checks the patch in both directions and requires the matching marker only for patched source. The probe's object hashes in `experiment.sha256` serve a separate purpose.

A [separate job](../.github/workflows/chromium-verify.yml) builds a portable archive with Chromium, runtime resources, notices, matching project source and upstream pins. It tests the archive in a network-isolated container. The intermediate Debian package contains upstream repository maintenance scripts. Do not install it.

To repeat only packaging and tests, open **Check packaged Chromium** on `main`. Set `candidate_run` to the completed build ID. The candidate must still be retained. Enable `measure` for image and browser resource benchmarks after functional verification. `origin.txt` records the build and verification revisions. The bundled source stays at the build revision. Run the driver, SDK and console from the verified application checkout to use its newer APIs.

[Chromium 159.0.8154.112 · Linux x64](https://github.com/luolongfei/BoringBrowser/actions/runs/52743869739) built on standard hosted runners with `image_limit` included and disabled by default. The original build passed 168 functional tests and two native image tests. Common objects through linking took 3 h 5 min. The final ccache counters recorded 46,945 hits in 47,068 cacheable calls, including the sample. [Headless measurements](../docs/benchmark.en.md) cover the full browser.

The [0.3.9 recheck](https://github.com/luolongfei/BoringBrowser/actions/runs/52783062767) passed 175 functional tests, two native driver tests and three image scenarios. It reused the Chromium binary and added the [better_any license](ci/notices/README.md). No resource benchmarks ran.

## Run a verified candidate

Download `chromium-linux-amd64-portable` and `chromium-candidate-tests` from one trusted, successful run. Extract the artifacts into separate directories named below. On Linux x64 with Docker Compose, stop tasks before switching builds.

```bash
set -euo pipefail
artifacts=/absolute/path/to/artifacts
pkg="$artifacts/chromium-linux-amd64-portable"
report="$artifacts/chromium-candidate-tests/candidate.txt"
export BB_ENGINE_ROOT="$pkg/engine"
grep -Fxq "archive=$(cut -d ' ' -f1 "$pkg/SHA256SUMS")" "$report"
(cd "$pkg/source" && sha256sum -c SHA256SUMS)
(cd "$pkg" && sha256sum -c SHA256SUMS && umask 022 && mkdir engine && tar -xJf chromium-linux-amd64-*.tar.xz -C engine)
python3 tools/verify_engine.py "$BB_ENGINE_ROOT" --report "$report" --manifest "$pkg/SHA256SUMS"
[ -f .env ] || python3 tools/init_env.py
docker compose -f compose.yaml -f compose.candidate.yaml up -d --build --wait
```

The portable archive preserves the generated credits. Chromium 159 lists a relative path for `better_any` 0.2.1. Packaging adds the [pinned Apache-2.0 text](ci/notices/README.md) beside those credits. `candidate-report/engine.json` records the executable hash, inner manifest hash and supplement status. Compare `chrome_sha256` across repacks. The archive hash changes when notices change.

Run the [offline check](../tools/verify_engine.py) from this checkout with Python 3.11 or later. It checks file hashes, runtime resources, licenses, executable modes and ELF architecture. `report_bound` requires a trusted report with an inner manifest digest. Older reports lack that field. Keep the archive check before extraction.

The driver uses CDP for positive image limits by default. Set `BB_NATIVE_IMAGE_LIMIT=1` only for a verified `image_limit` build. The driver checks the binary against its adjacent `image-response-limit.sha256` before any profile cleanup. Missing or mismatched files stop the launch. Set it back to `0` for CDP.

Use a fresh extraction directory for each release. Keep `BB_ENGINE_ROOT` and both `-f` flags for candidate commands. Once the driver is healthy, start the optional console on 8832 without recreating the driver.

```sh
docker compose -f compose.yaml -f compose.candidate.yaml --profile admin up -d --build --no-deps --wait admin
```

To restore Headless Shell, stop running browser tasks and run `docker compose -f compose.yaml up -d --build --wait driver api`. This keeps the data volume.
