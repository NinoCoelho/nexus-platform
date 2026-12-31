# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Platform configuration — NEXUS_PLATFORM_HOME + platform.toml.

platform.toml is `0600` in production (it contains references to keys by env
name — never inline keys, same pattern as nexus: `key_env`).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .enterprise_config import EnterpriseConfig
from .model_caps import normalize_deployment, normalize_levels, normalize_quality
from .push_apns import ApnsConfig


MAX_ATTEMPTS_RANGE = (1, 8)


def _clamp_attempts(value: object) -> int:
    """[routing] max_total_attempts: integer clamped to 1..8; invalid value
    (text, bool, None) falls back to the default 4 instead of taking down boot."""
    lo, hi = MAX_ATTEMPTS_RANGE
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 4
    try:
        return max(lo, min(hi, int(value)))
    except ValueError:
        return 4


def _clamp_ttft(value: object) -> float:
    """[routing] ttft_timeout_s: number 0..300 (0 = off); invalid value → 0 (off)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(max(0.0, min(300.0, value)))


def _catalog_ttl(value: object) -> int:
    """[catalog] ttl_hours: integer 1..720; invalid (text, bool, <=0) → 6."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 720:
        return 6
    return value


DEFAULT_CLASSIFIER_THRESHOLDS = (0.15, 0.35, 0.60)  # spec §20: simple/medium/complex
DEFAULT_CLASSIFIER_TIMEOUT_MS = 500


@dataclass(frozen=True)
class ClassifierConfig:
    """[routing.classifier] — NAIE phase 5. Hashable (tuples only): the classifier
    registry uses the config as a key. The default is the heuristic; the ONNX is
    an OPTIONAL upgrade (the artifact, tokenizer and I/O names belong to the
    operator — nothing is downloaded or shipped)."""

    implementation: str = "heuristic"  # "heuristic" | "onnx" | "spawn_router"
    model_path: str = ""
    tokenizer_path: str = ""
    input_names: tuple[str, ...] = ("input_ids", "attention_mask")
    output: str = "score"  # "score" | "logits"
    labels: tuple[str, ...] = ("simple", "medium", "complex", "advanced")
    thresholds: tuple[float, float, float] = DEFAULT_CLASSIFIER_THRESHOLDS
    max_tokens: int = 512
    timeout_ms: int = DEFAULT_CLASSIFIER_TIMEOUT_MS
    shadow_compare: bool = False
    # implementation = "spawn_router" (public ONNX model, downloaded on demand)
    spm_path: str = ""  # empty = <models_dir>/spm.model
    temperature_path: str = ""  # empty = <models_dir>/temperature_scaling.json
    auto_download: bool = True
    download_base: str = ""  # optional mirror (default: huggingface.co, pinned revision)
    models_dir: str = ""  # <platform home>/models/spawn-router (derived)

    @classmethod
    def from_raw(cls, raw: object, home: Path | None = None) -> "ClassifierConfig":
        """Tolerant like the rest of [routing]: an invalid value falls back to the default
        instead of taking down boot (unknown implementation = heuristic)."""
        if not isinstance(raw, dict):
            return cls()
        d = cls()

        def _str_list(key: str, default: tuple[str, ...]) -> tuple[str, ...]:
            val = raw.get(key)
            if isinstance(val, list) and val and all(isinstance(v, str) and v for v in val):
                return tuple(val)
            return default

        def _int(key: str, default: int, lo: int) -> int:
            val = raw.get(key, default)
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                return default
            return max(lo, int(val))

        impl = str(raw.get("implementation", "heuristic")).strip().lower()
        output = str(raw.get("output", d.output)).strip().lower()
        thr = raw.get("thresholds")
        thresholds = d.thresholds
        if isinstance(thr, dict):
            try:
                cand = tuple(
                    float(thr.get(k, dflt))
                    for k, dflt in zip(("simple", "medium", "complex"), d.thresholds)
                )
                if cand[0] <= cand[1] <= cand[2]:  # thresholds must be increasing
                    thresholds = cand  # type: ignore[assignment]
            except (TypeError, ValueError):
                pass
        return cls(
            implementation=impl if impl in ("heuristic", "onnx", "spawn_router") else "heuristic",
            model_path=str(raw.get("model_path", "") or ""),
            tokenizer_path=str(raw.get("tokenizer_path", "") or ""),
            input_names=_str_list("input_names", d.input_names),
            output=output if output in ("score", "logits") else d.output,
            labels=_str_list("labels", d.labels),
            thresholds=thresholds,
            max_tokens=_int("max_tokens", d.max_tokens, 1),
            timeout_ms=_int("timeout_ms", d.timeout_ms, 1),
            shadow_compare=raw.get("shadow_compare", False) is True,
            spm_path=str(raw.get("spm_path", "") or ""),
            temperature_path=str(raw.get("temperature_path", "") or ""),
            auto_download=raw.get("auto_download", True) is not False,
            download_base=str(raw.get("download_base", "") or "").strip(),
            models_dir=str(home / "models" / "spawn-router") if home is not None else "",
        )


@dataclass(frozen=True)
class ModelEntry:
    """A model exposed to workers via the gateway's LLM proxy."""

    name: str
    base_url: str  # upstream OpenAI-compat, ex "https://api.openai.com/v1"
    api_key_env: str  # NAME of the env var holding the key — never the inline key
    upstream_model: str  # real id sent to the upstream
    input_price_per_mtok: float = 0.0
    output_price_per_mtok: float = 0.0
    default: bool = False
    # Provider that served (v2.1) — "" on a legacy/toml-mirror row. Carries
    # the auth (provider key) and the usage trail without re-reading the DB per attempt.
    provider_id: str = ""
    # Capabilities (0 = unknown window; vision False = no vision/no info).
    vision: bool = False
    context_window: int = 0
    # NAIE phase 1: declared reasoning ([] = unsupported), per-domain quality,
    # deployment ('' = derive from the provider), routing flags and
    # cached input price (None = unknown — never 0).
    reasoning_levels: tuple[str, ...] = ()
    quality: dict[str, float] = field(default_factory=dict)
    deployment: str = ""
    routing_enabled: bool = True
    allow_fallback: bool = True
    cached_input_price_per_mtok: float | None = None
    # Set = the model serves ONLY this user (claude_code providers use a personal sign-in).
    owner_user_id: str = ""


@dataclass
class PlatformConfig:
    data_dir: Path
    gateway_base_url: str  # URL through which workers reach the proxy
    jwt_ttl_minutes: int
    worker_idle_secs: int
    worker_cap: int
    spawn_timeout_secs: int
    sweep_secs: int
    seed_skills: str | None
    bridge_tools: list[str]
    default_model: str | None
    models: dict[str, ModelEntry] = field(default_factory=dict)
    web_dist: str | None = None  # override of the built UI dir ([server] web_dist)
    # Address through which CLIENTS (iPhone, extension) reach the gateway — embedded
    # in the pairing QR. [server] public_url or NEXUS_PLATFORM_PUBLIC_URL; empty = request origin.
    public_url: str | None = None
    # [server] update_command — self-update ("Atualizar" in the master shell):
    # the command that deploys the new version. Default: scripts/server-update.sh
    # (host a1, tag-based); garoupa sets `nexus-update` in its platform.toml.
    # Override: NEXUS_PLATFORM_UPDATE_COMMAND or [server] update_command.
    update_command: str = "scripts/server-update.sh"
    # [server] checkout_path — git checkout the update command runs in (also the
    # source of the running SHA). Empty = repo root inferred from this file.
    # Override: NEXUS_PLATFORM_CHECKOUT_PATH or [server] checkout_path.
    checkout_path: str = ""
    # [terminal] — server terminal sandbox (docs/server-terminal.md)
    terminal_enabled: bool = False
    terminal_image: str = "nexus-terminal:latest"
    terminal_docker_bin: str = "docker"
    terminal_idle_secs: int = 900
    # [workers] cpus — CPU quota of each worker, in cores (cgroup v2; see cgroups.py).
    # 0 = no quota. Has effect only when the gateway's unit is delegated.
    worker_cpus: float = 4.0
    # [workers] keep_alive_published_dashboards — spares from inactivity eviction the worker
    # whose owner has a published dashboard (it is the one that rebuilds the TVs' snapshot).
    keep_alive_published_dashboards: bool = True
    # [workers] keep_alive_connected_satellites — a user with a connected computer expects
    # their schedules to run and notify, and those live in the worker.
    keep_alive_connected_satellites: bool = True
    # [routing] — per-request attempt cap in the LLM proxy (escalation
    # ladder, NAIE 3.2): primary + retry + fallback + escalation.
    max_total_attempts: int = 4
    # [routing] ttft_timeout_s — first-token deadline for STREAMING upstream calls (seconds,
    # 0 = off, max 300). No first body byte in time = the model is stalled: the ladder moves
    # on (never repeating the same model). Only applies before the first chunk reaches the client.
    ttft_timeout_s: float = 0.0
    # [routing] shadow — NAIE phase 4: serve via the LEGACY selection and only log
    # what the policies would have chosen (compare with the baseline before enabling).
    shadow: bool = False
    # [routing.classifier] — complexity classifier (NAIE phase 5)
    classifier: ClassifierConfig = field(default_factory=ClassifierConfig)
    # [catalog] — suggesting model values via the public catalog (OpenRouter)
    catalog_enabled: bool = True
    catalog_ttl_hours: int = 6
    # [auth.oidc] / [sharepoint] / [kb] — Fase 5 (enterprise_config.py)
    enterprise: EnterpriseConfig = field(default_factory=EnterpriseConfig)

    # [push.apns] — Apple push for the iOS app (push_apns.py); empty = off
    apns: ApnsConfig = field(default_factory=ApnsConfig)

    # "server" or "standalone" (single-user Mac app). Env only (NEXUS_PLATFORM_EDITION): it
    # belongs to the process, so a restored platform.toml can never change it.
    edition: str = "server"

    @property
    def standalone(self) -> bool:
        return self.edition == "standalone"

    @classmethod
    def load(cls) -> "PlatformConfig":
        config = cls._load()
        if os.environ.get("NEXUS_PLATFORM_EDITION") == "standalone":
            from .standalone import harden

            return harden(config)
        return config

    @classmethod
    def _load(cls) -> "PlatformConfig":
        data_dir = Path(
            os.environ.get("NEXUS_PLATFORM_HOME", "~/.nexus-platform")
        ).expanduser()
        cfg_path = data_dir / "platform.toml"
        raw: dict = {}
        if cfg_path.exists():
            raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        server_cfg = raw.get("server", {})
        workers_cfg = raw.get("workers", {})
        terminal_cfg = raw.get("terminal", {})
        routing_cfg = raw.get("routing", {})
        catalog_cfg = raw.get("catalog", {})
        if not isinstance(catalog_cfg, dict):
            catalog_cfg = {}
        models: dict[str, ModelEntry] = {}
        default_model: str | None = None
        for m in raw.get("models", []):
            entry = ModelEntry(
                name=m["name"],
                base_url=m["base_url"],
                api_key_env=m.get("api_key_env", ""),
                upstream_model=m.get("model", m["name"]),
                input_price_per_mtok=float(m.get("input_price_per_mtok", 0)),
                output_price_per_mtok=float(m.get("output_price_per_mtok", 0)),
                default=bool(m.get("default", False)),
                reasoning_levels=tuple(normalize_levels(m.get("reasoning_levels", []))),
                quality=normalize_quality(m.get("quality", {})),
                deployment=normalize_deployment(m.get("deployment", "")),
                routing_enabled=bool(m.get("routing_enabled", True)),
                allow_fallback=bool(m.get("allow_fallback", True)),
                cached_input_price_per_mtok=(
                    float(m["cached_input_price_per_mtok"])
                    if m.get("cached_input_price_per_mtok") is not None
                    else None
                ),
            )
            models[entry.name] = entry
            if entry.default:
                default_model = entry.name
        if default_model is None and models:
            default_model = next(iter(models))
        return cls(
            data_dir=data_dir,
            gateway_base_url=os.environ.get(
                "NEXUS_PLATFORM_GATEWAY_URL", "http://127.0.0.1:18900"
            ),
            jwt_ttl_minutes=int(server_cfg.get("jwt_ttl_minutes", 5_256_000)),
            worker_idle_secs=int(workers_cfg.get("idle_secs", 1800)),
            worker_cap=int(workers_cfg.get("cap", 16)),
            spawn_timeout_secs=int(workers_cfg.get("spawn_timeout_secs", 90)),
            sweep_secs=int(workers_cfg.get("sweep_secs", 30)),
            worker_cpus=float(workers_cfg.get("cpus", 4.0)),
            seed_skills=workers_cfg.get("seed_skills") or None,
            keep_alive_published_dashboards=bool(
                workers_cfg.get("keep_alive_published_dashboards", True)
            ),
            keep_alive_connected_satellites=bool(
                workers_cfg.get("keep_alive_connected_satellites", True)
            ),
            bridge_tools=[
                t.strip() for t in str(workers_cfg.get("bridge_tools", "")).split(",") if t.strip()
            ],
            web_dist=server_cfg.get("web_dist"),
            public_url=(
                os.environ.get("NEXUS_PLATFORM_PUBLIC_URL") or server_cfg.get("public_url") or None
            ),
            update_command=(
                os.environ.get("NEXUS_PLATFORM_UPDATE_COMMAND")
                or str(server_cfg.get("update_command") or "scripts/server-update.sh")
            ),
            checkout_path=(
                os.environ.get("NEXUS_PLATFORM_CHECKOUT_PATH")
                or str(server_cfg.get("checkout_path") or "")
            ),
            terminal_enabled=bool(terminal_cfg.get("enabled", False)),
            terminal_image=str(terminal_cfg.get("image", "nexus-terminal:latest")),
            terminal_docker_bin=str(terminal_cfg.get("docker_bin", "docker")),
            terminal_idle_secs=int(terminal_cfg.get("idle_secs", 900)),
            max_total_attempts=_clamp_attempts(routing_cfg.get("max_total_attempts", 4)),
            ttft_timeout_s=_clamp_ttft(routing_cfg.get("ttft_timeout_s", 0)),
            shadow=routing_cfg.get("shadow", False) is True,
            classifier=ClassifierConfig.from_raw(routing_cfg.get("classifier"), data_dir),
            catalog_enabled=catalog_cfg.get("enabled", True) is not False,
            catalog_ttl_hours=_catalog_ttl(catalog_cfg.get("ttl_hours", 6)),
            enterprise=EnterpriseConfig.from_toml(raw),
            apns=ApnsConfig.from_toml(raw),
            default_model=default_model,
            models=models,
        )

    @property
    def cache_dir(self) -> Path:
        """MODEL cache shared on the host (outside the user's HOME):
        fastembed/HF don't re-download 90MB per new user. Override:
        NEXUS_PLATFORM_CACHE_DIR."""
        override = os.environ.get("NEXUS_PLATFORM_CACHE_DIR")
        if override:
            return Path(override).expanduser()
        return Path.home() / ".nexus-platform-cache"

    @property
    def web_dist_dir(self) -> Path | None:
        """built dist of the UI (web/dist). Override: NEXUS_PLATFORM_WEB_DIST
        or [server] web_dist in platform.toml. None when it doesn't exist —
        the gateway then works as an API only."""
        override = os.environ.get("NEXUS_PLATFORM_WEB_DIST")
        candidates = []
        if override:
            candidates.append(Path(override).expanduser())
        if self.web_dist:
            candidates.append(Path(self.web_dist).expanduser())
        # repo layout: server/src/nexus_platform_server/config.py → root/web/dist
        candidates.append(Path(__file__).resolve().parents[3] / "web" / "dist")
        for candidate in candidates:
            if (candidate / "index.html").is_file():
                return candidate
        return None

    @property
    def checkout_dir(self) -> Path | None:
        """git checkout the update command runs in (version polling + POST
        /admin/update). Empty checkout_path = repo root inferred from this
        file (server/src/nexus_platform_server/config.py → repo root)."""
        if self.checkout_path:
            return Path(self.checkout_path).expanduser()
        root = Path(__file__).resolve().parents[3]
        return root if (root / ".git").exists() else None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "platform.db"

    @property
    def ipc_dir(self) -> Path:
        return self.data_dir / "ipc"

    @property
    def socket_dir(self) -> Path:
        """SHORT dir for the UDS sockets (AF_UNIX path limit ~104
        chars on macOS; test tmp overflows). A hash of data_dir keeps the
        dir stable across restarts (the orphan reaper keeps working).
        Pid/log/diagnostics stay in ipc_dir."""
        import hashlib
        import tempfile

        tag = hashlib.sha256(str(self.data_dir).encode()).hexdigest()[:8]
        return Path(tempfile.gettempdir()) / f"nxp-sock-{tag}"

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    def model(self, name: str | None) -> ModelEntry | None:
        if name and name in self.models:
            return self.models[name]
        if self.default_model:
            return self.models.get(self.default_model)
        return None
