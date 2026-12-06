# TSUMIKI Open-Source Analog IC Layout Workbench & SKY130 Verifier Container
# Pairs with vLLM (keio-csg/tsumiki-27b-fp8 or keio-csg/tsumiki-9b-lora) via docker-compose.yml.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PDK_ROOT=/opt/pdk \
    PDK=sky130A \
    VOLARE_HOME=/opt/pdk \
    TSUMIKI_GUI_HOST=0.0.0.0 \
    TSUMIKI_GUI_PORT=7860 \
    VLLM_NO_USAGE_STATS=1 \
    DO_NOT_TRACK=1 \
    HF_HUB_DISABLE_TELEMETRY=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv python3-dev \
    bubblewrap git curl ca-certificates build-essential \
    magic netgen-lvs ngspice klayout \
    tcl-dev tk-dev libx11-dev libcairo2-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml requirements.txt README.md LICENSE ./
COPY tsumiki ./tsumiki
COPY verifier ./verifier
COPY eval ./eval
COPY gui ./gui
COPY benchmarks ./benchmarks
COPY scripts ./scripts

RUN python3 -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir --upgrade pip && \
    /opt/venv/bin/pip install --no-cache-dir -e . volare

ENV PATH="/opt/venv/bin:${PATH}"

# Optional build-arg to bake SKY130A PDK into the image (set INSTALL_SKY130=1)
ARG INSTALL_SKY130=1
ARG SKY130_COMMIT=0fe599b2afb6708d281543108caf8310912f54af
RUN if [ "$INSTALL_SKY130" = "1" ]; then \
      mkdir -p "$PDK_ROOT" && volare enable --pdk sky130 "$SKY130_COMMIT"; \
    fi

EXPOSE 7860

CMD ["bash", "scripts/run_gui.sh"]
