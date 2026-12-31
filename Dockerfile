# syntax=docker/dockerfile:1
FROM node:24-bookworm-slim AS ui
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
RUN npm run build && find dist/assets -type f \( -name '*.js' -o -name '*.css' \) -exec gzip -9k {} +

FROM python:3.12-slim-bookworm AS base
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BB_HOST=0.0.0.0 BB_DATA=/home/bb/data BB_SOCKET=/home/bb/run/driver.sock
RUN useradd -m -u 10001 bb && install -d -o bb -g bb -m 700 /home/bb/data /home/bb/run

FROM base AS wheel
RUN apt-get update && apt-get install -y --no-install-recommends g++
COPY pyproject.toml setup.py MANIFEST.in LICENSE README.md ./
COPY core/native/ ./core/native/
COPY boringbrowser ./boringbrowser
RUN pip wheel --no-deps --wheel-dir /wheel . && python -m zipfile -l /wheel/boringbrowser*.whl | grep -E '_socks5.*[.]so'

FROM base AS api
COPY deploy/constraints.txt /app/constraints.txt
RUN pip install --no-cache-dir -c /app/constraints.txt 'aiohttp>=3.12,<4'
COPY boringbrowser/gateway.py ./
USER bb
ENTRYPOINT ["python", "gateway.py"]
CMD ["api"]

FROM base AS chromium-deps
COPY deploy/constraints.txt /app/constraints.txt
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/engines
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && pip install --no-cache-dir -c /app/constraints.txt 'playwright>=1.60,<2' \
    && playwright install-deps chromium && rm -rf /var/lib/apt/lists/*

# Mount the extracted package read-only and set BB_CHROME to its executable.
FROM chromium-deps AS candidate-driver
COPY --from=wheel /wheel /wheel
RUN pip install --no-cache-dir -c /app/constraints.txt /wheel/*.whl && python -c 'import boringbrowser._socks5'
USER bb
ENTRYPOINT ["boringbrowser"]
CMD ["driver"]

FROM candidate-driver AS candidate-check
USER root
RUN apt-get update && apt-get install -y --no-install-recommends xauth xvfb x11-xserver-utils x11-utils \
    && pip install --no-cache-dir -c /app/constraints.txt pytest pytest-asyncio \
    && rm -rf /var/lib/apt/lists/*
USER bb
ENTRYPOINT ["xvfb-run", "-a", "python", "-m", "pytest", "-o", "asyncio_mode=auto", "-p", "no:cacheprovider", "-q"]
CMD ["/tests/test_desktop_linux.py"]

# Cache downloads independently of project code. The default driver ships only the shell.
FROM chromium-deps AS headless-shell
RUN playwright install --only-shell chromium

FROM candidate-driver AS driver
COPY --link --from=headless-shell /opt/engines/ /opt/engines/

FROM candidate-check AS desktop-check
COPY --link --from=headless-shell /opt/engines/ /opt/engines/
USER root
RUN playwright install --no-shell chromium
USER bb
CMD ["/tests/test_desktop.py", "/tests/test_desktop_linux.py", "/tests/test_window_layout_linux.py", "/tests/test_startup_window.py"]

FROM api AS admin
COPY --from=ui /app/dist /app/static
ENV BB_STATIC=/app/static BB_DOCKER=1
EXPOSE 8832
CMD ["web"]
