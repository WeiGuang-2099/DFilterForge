# syntax=docker/dockerfile:1.7

ARG UBUNTU_IMAGE=ubuntu:24.04
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.9.28
# Every receipt records the tshark binary's hash, and a newer compiler or
# linker builds another binary from the same source. So tshark's build
# keeps the Ubuntu image and archive it was compiled from on 2026-12-10.
ARG TSHARK_BUILD_IMAGE=ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391
ARG TSHARK_BUILD_SNAPSHOT=20261210T120000Z

FROM ${TSHARK_BUILD_IMAGE} AS tshark-build

ARG TSHARK_BUILD_SNAPSHOT
ARG WIRESHARK_VERSION=4.6.8
ARG WIRESHARK_SHA256=c0f1ccf217bc0d3b51a9c03ea178b0f7df682e475da26a2d21cd4a1bdd9579d0

ENV DEBIAN_FRONTEND=noninteractive

# The snapshot service answers only over HTTPS, so the certificates come
# first, from the current archive; they take no part in the compile. The
# current lists are then dropped, so every other package is the snapshot's.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && echo "APT::Snapshot \"${TSHARK_BUILD_SNAPSHOT}\";" \
        > /etc/apt/apt.conf.d/50snapshot \
    && apt-get update \
    && apt-get install --yes --no-install-recommends \
        bison \
        build-essential \
        ca-certificates \
        cmake \
        curl \
        flex \
        libc-ares-dev \
        libgcrypt20-dev \
        libglib2.0-dev \
        libgnutls28-dev \
        liblz4-dev \
        libmaxminddb-dev \
        libnghttp2-dev \
        libpcap-dev \
        libpcre2-dev \
        libsnappy-dev \
        libspeexdsp-dev \
        libxml2-dev \
        libzstd-dev \
        ninja-build \
        pkg-config \
        python3 \
        xz-utils \
        zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build

# all-versions/ keeps every release; download/src/ keeps only current ones
# and dropped 4.6.8 once its successor shipped.
RUN curl --fail --location --proto '=https' --tlsv1.2 \
        --output wireshark.tar.xz \
        "https://www.wireshark.org/download/src/all-versions/wireshark-${WIRESHARK_VERSION}.tar.xz" \
    && echo "${WIRESHARK_SHA256}  wireshark.tar.xz" | sha256sum --check - \
    && tar --extract --file wireshark.tar.xz \
    && cmake \
        -S "wireshark-${WIRESHARK_VERSION}" \
        -B out \
        -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/opt/wireshark \
        -DBUILD_wireshark=OFF \
        -DBUILD_stratoshark=OFF \
        -DBUILD_tshark=ON \
        -DBUILD_dumpcap=OFF \
        -DBUILD_rawshark=OFF \
        -DBUILD_text2pcap=OFF \
        -DBUILD_mergecap=OFF \
        -DBUILD_reordercap=OFF \
        -DBUILD_editcap=OFF \
        -DBUILD_capinfos=OFF \
        -DBUILD_captype=OFF \
        -DBUILD_randpkt=OFF \
        -DBUILD_androiddump=OFF \
        -DBUILD_sshdump=OFF \
        -DBUILD_ciscodump=OFF \
        -DBUILD_dpauxmon=OFF \
        -DBUILD_randpktdump=OFF \
        -DENABLE_PLUGINS=OFF \
        -DENABLE_LUA=OFF \
    && cmake --build out --parallel 2 \
    && cmake --install out \
    && /opt/wireshark/bin/tshark --version | grep --fixed-strings \
        "TShark (Wireshark) ${WIRESHARK_VERSION}"

FROM ${UV_IMAGE} AS uv-bin

FROM ${UBUNTU_IMAGE} AS python-build

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates python3.12 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv-bin /uv /usr/local/bin/uv

WORKDIR /workspace

COPY pyproject.toml uv.lock README.md ./
COPY src ./src

RUN uv export --frozen --no-dev --no-emit-project \
        --format requirements-txt --output-file /tmp/requirements.txt \
    && uv build --wheel --out-dir /wheels \
    && cp /tmp/requirements.txt /wheels/requirements.txt

FROM ${UBUNTU_IMAGE} AS runtime

ARG WIRESHARK_VERSION=4.6.8

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PATH=/opt/dfilterforge/bin:/opt/wireshark/bin:${PATH} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=UTC

RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        ca-certificates \
        libc-ares2 \
        libgcrypt20 \
        libglib2.0-0t64 \
        libgnutls30t64 \
        liblz4-1 \
        libmaxminddb0 \
        libnghttp2-14 \
        libpcap0.8t64 \
        libpcre2-8-0 \
        libsnappy1v5 \
        libspeexdsp1 \
        libxml2 \
        libzstd1 \
        python3.12 \
        python3.12-venv \
        tzdata \
        zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && python3.12 -m venv /opt/dfilterforge \
    && groupadd --gid 10001 dfilterforge \
    && useradd --uid 10001 --gid 10001 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin dfilterforge \
    && install --directory --owner=10001 --group=10001 \
        /workspace /workspace/artifacts \
    && printf '%s\n' '/opt/wireshark/lib' \
        >/etc/ld.so.conf.d/wireshark.conf

COPY --from=tshark-build /opt/wireshark /opt/wireshark
COPY --from=python-build /wheels /wheels

RUN ldconfig \
    && /opt/dfilterforge/bin/pip install --no-cache-dir --require-hashes \
        --requirement /wheels/requirements.txt \
    && /opt/dfilterforge/bin/pip install --no-cache-dir --no-deps /wheels/*.whl \
    && rm -rf /wheels \
    && tshark --version | grep --fixed-strings \
        "TShark (Wireshark) ${WIRESHARK_VERSION}" \
    && dfilterforge --version

# Freeze the entire inventory from the same binary and isolated profile used by
# compilation and capture execution. The isolation lives in runner.py, which
# replaces the whole subprocess environment (WIRESHARK_CONFIG_DIR=/nonexistent)
# for every tshark call, so the image sets no profile directory of its own.
# Runtime queries load only referenced fields.
RUN dfilterforge catalog freeze --output /opt/dfilterforge/catalog.sqlite3 \
    && chmod 0444 /opt/dfilterforge/catalog.sqlite3

WORKDIR /workspace
USER 10001:10001

ENTRYPOINT ["dfilterforge"]
CMD ["doctor"]

FROM runtime AS test

USER root
ENV UV_CACHE_DIR=/tmp/uv-cache \
    COVERAGE_FILE=/tmp/.coverage \
    PYLINTHOME=/tmp/pylint \
    XDG_CACHE_HOME=/tmp/cache \
    HYPOTHESIS_STORAGE_DIRECTORY=/tmp/hypothesis
RUN apt-get update \
    && apt-get install --yes --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv-bin /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY tests ./tests
COPY pcap_lab ./pcap_lab
COPY scripts ./scripts
# The frozen training set, which tests/test_train_split.py checks.
COPY data ./data
# The hosted model run commands, which tests/test_model_run.py parses. The
# rest of docs/ stays out, so the tests that read it still skip here.
COPY docs/usage.md ./docs/usage.md
# The Modal glue and the scripts it runs on the GPU, which
# tests/test_modal_glue.py, tests/test_sample_pool.py,
# tests/test_pair_rows.py and tests/test_preference_runs.py read without
# modal, torch or vLLM installed.
COPY modal ./modal
COPY training/train_sft.py training/sample_pool.py training/pair_rows.py \
    training/preference_run.py training/train_dpo.py \
    training/train_control.py ./training/

RUN uv sync --frozen --extra dev

USER 10001:10001
ENTRYPOINT ["uv", "run", "--frozen", "--no-sync", "--extra", "dev"]
CMD ["pytest", "--cov", "--cov-branch", "-o", "cache_dir=/tmp/pytest-cache"]

FROM test AS dev

CMD ["python", "-m", "dfilterforge", "doctor"]
