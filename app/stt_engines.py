"""Speech-to-Text (STT) engine registry and capability metadata."""
from __future__ import annotations

from dataclasses import dataclass

from i18n import t

DEFAULT_STT_ENGINE = "whisper_turbo"


@dataclass(frozen=True)
class SttEngineSpec:
    """Metadata and hardware requirements for one STT model."""

    key: str
    label: str
    languages: tuple[str, ...]
    lang_badge: str
    hardware_badge: str
    quality_badge: str
    speed_badge: str
    timestamps: bool
    timestamp_label: str
    runtime: str  # "onnx" | "whisper_cpp" | "qwen_asr" | "sherpa_onnx"
    repo_id: str
    model_size_mb: int
    runtime_size_mb: int
    requires_cuda: bool
    cpu_ok: bool
    gated: bool
    license: str
    order: int
    notice: str = ""

    @property
    def total_download_mb(self) -> int:
        return self.model_size_mb + self.runtime_size_mb

    def size_label(self) -> str:
        """Human-readable size using Turkish comma decimal separator."""
        if self.total_download_mb >= 1000:
            return f"{self.total_download_mb / 1000:.1f} GB".replace(".", ",")
        return f"{self.total_download_mb} MB"


_EURO_25 = (
    "en", "de", "fr", "es", "it", "pt", "nl", "pl", "sv", "da", "fi", "no",
    "cs", "sk", "hu", "ro", "bg", "hr", "sl", "el", "et", "lv", "lt", "mt", "uk",
)

_COHERE_14 = (
    "en", "de", "fr", "es", "it", "pt", "nl", "pl", "ru", "ar", "hi", "ja", "ko", "zh",
)

_QWEN_30 = (
    "tr", "en", "zh", "de", "fr", "es", "it", "pt", "ru", "ja", "ko", "ar",
    "hi", "nl", "pl", "sv", "da", "fi", "no", "el", "he", "id", "ms", "th",
    "vi", "tl", "uk", "cs", "ro", "hu",
)

_WHISPER_CORE = (
    "tr", "en", "de", "fr", "es", "it", "pt", "ru", "ja", "ko", "zh", "ar",
    "hi", "nl", "pl", "sv", "da", "fi", "no", "el", "he", "id", "ms", "th",
    "vi", "uk", "cs", "ro", "hu", "bg",
)

STT_ENGINES: dict[str, SttEngineSpec] = {
    "balbal_v2": SttEngineSpec(
        key="balbal_v2",
        label="balbal-v2",
        languages=("tr",),
        lang_badge="Türkçe",
        hardware_badge="CPU",
        quality_badge="%5.22 TR / %9.46 Tel",
        speed_badge="236× RT",
        timestamps=False,
        timestamp_label="Yok",
        runtime="onnx",
        repo_id="erayyapagci/balbal-v2",
        model_size_mb=186,
        runtime_size_mb=0,
        requires_cuda=False,
        cpu_ok=True,
        gated=False,
        license="Community 1.0",
        order=0,
        notice="Ultra hafif Türkçe CPU modeli; zaman damgası üretmez.",
    ),
    "balbal_v2_manas": SttEngineSpec(
        key="balbal_v2_manas",
        label="balbal-v2-manas",
        languages=("tr", "en"),
        lang_badge="TR + EN",
        hardware_badge="CPU",
        quality_badge="%4.06 TR / %8.20 Tel",
        speed_badge="123× RT",
        timestamps=False,
        timestamp_label="Yok",
        runtime="onnx",
        repo_id="erayyapagci/balbal-v2-manas",
        model_size_mb=352,
        runtime_size_mb=0,
        requires_cuda=False,
        cpu_ok=True,
        gated=False,
        license="Community 1.0",
        order=1,
        notice="Türkçe doğal konuşmada en yüksek doğruluk; zaman damgası üretmez.",
    ),
    "whisper_turbo": SttEngineSpec(
        key="whisper_turbo",
        label="Whisper large-v3-turbo",
        languages=_WHISPER_CORE,
        lang_badge="99 Dil (TR+EN)",
        hardware_badge="CPU / AMD / CUDA",
        quality_badge="%4.07 TR / %7.8 EN",
        speed_badge="1.6× CPU / GPU",
        timestamps=True,
        timestamp_label="Var",
        runtime="whisper_cpp",
        repo_id="deepdml/faster-whisper-large-v3-turbo-ct2",
        model_size_mb=1500,
        runtime_size_mb=0,
        requires_cuda=False,
        cpu_ok=True,
        gated=False,
        license="MIT",
        order=2,
        notice="99 dil desteği, yerleşik zaman damgası ve AMD Vulkan/CUDA uyumluluğu.",
    ),
    "parakeet_v2": SttEngineSpec(
        key="parakeet_v2",
        label="Parakeet TDT 0.6B v2",
        languages=("en",),
        lang_badge="İngilizce",
        hardware_badge="CPU / CUDA",
        quality_badge="%6.91 EN",
        speed_badge="18–30× CPU",
        timestamps=True,
        timestamp_label="Var",
        runtime="sherpa_onnx",
        repo_id="csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8",
        model_size_mb=629,
        runtime_size_mb=0,
        requires_cuda=False,
        cpu_ok=True,
        gated=False,
        license="CC-BY-4.0",
        order=3,
        notice="Yalnız İngilizce; CPU'da çok hızlı ve yerleşik zaman damgalı.",
    ),
    "parakeet_v3": SttEngineSpec(
        key="parakeet_v3",
        label="Parakeet TDT 0.6B v3",
        languages=_EURO_25,
        lang_badge="25 Dil (EN)",
        hardware_badge="CPU / CUDA",
        quality_badge="%7.04 EN",
        speed_badge="18–30× CPU",
        timestamps=True,
        timestamp_label="Var",
        runtime="sherpa_onnx",
        repo_id="csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
        model_size_mb=640,
        runtime_size_mb=0,
        requires_cuda=False,
        cpu_ok=True,
        gated=False,
        license="CC-BY-4.0",
        order=4,
        notice="İngilizce + 25 Avrupa dili (Türkçe hariç); yerleşik zaman damgalı.",
    ),
    "qwen3_asr": SttEngineSpec(
        key="qwen3_asr",
        label="Qwen3-ASR 1.7B",
        languages=_QWEN_30,
        lang_badge="30 Dil (TR+EN)",
        hardware_badge="CPU / ONNX",
        quality_badge="%6.15 EN / %6.52 TR",
        speed_badge="CPU / ONNX",
        timestamps=True,
        timestamp_label="Var (Hizalama)",
        runtime="sherpa_onnx",
        repo_id="ilmina/qwen3-asr-1.7b-sherpa-onnx",
        model_size_mb=2293,
        runtime_size_mb=0,
        requires_cuda=False,
        cpu_ok=True,
        gated=False,
        license="Apache-2.0",
        order=5,
        notice="30 dil (TR+EN); INT8 ONNX ile CPU'da çevrimdışı çalışır.",
    ),
    "cohere_transcribe": SttEngineSpec(
        key="cohere_transcribe",
        label="Cohere Transcribe 03-2026",
        languages=_COHERE_14,
        lang_badge="14 Dil (EN)",
        hardware_badge="CPU / ONNX",
        quality_badge="%6.72 EN",
        speed_badge="924× GPU",
        timestamps=True,
        timestamp_label="Var (10 ms)",
        runtime="sherpa_onnx",
        repo_id="csukuangfj2/sherpa-onnx-cohere-transcribe-14-lang-int8-2026-04-01",
        model_size_mb=2754,
        runtime_size_mb=0,
        requires_cuda=False,
        cpu_ok=True,
        gated=False,
        license="Apache-2.0*",
        order=6,
        notice="14 dil (Türkçe hariç); INT8 ONNX ile CPU'da çevrimdışı çalışır.",
    ),
}


def spec(key: str) -> SttEngineSpec:
    """Return STT engine spec; unknown keys fall back to DEFAULT_STT_ENGINE."""
    return STT_ENGINES.get(key) or STT_ENGINES[DEFAULT_STT_ENGINE]


def ordered() -> tuple[SttEngineSpec, ...]:
    return tuple(sorted(STT_ENGINES.values(), key=lambda e: e.order))


def keys() -> tuple[str, ...]:
    return tuple(e.key for e in ordered())


def availability(
    spec_: SttEngineSpec,
    *,
    cuda: bool,
    disk_free_gb: float = 0.0,
) -> tuple[bool, str]:
    """Check whether this STT engine can run on the current hardware."""
    if spec_.requires_cuda and not cuda:
        return (
            False,
            t("Bu bilgisayarda NVIDIA ekran kartı / CUDA bulunamadı. "
              "Bu motor yalnız CUDA'lı bilgisayarlarda çalışır."),
        )
    needed_gb = spec_.total_download_mb / 1000
    if disk_free_gb and disk_free_gb < needed_gb:
        return (
            False,
            t("Yeterli disk alanı yok: {needed:.1f} GB gerekiyor, "
              "{free:.1f} GB boş.", needed=needed_gb, free=disk_free_gb),
        )
    return (True, "")


_RUNTIME_MODULES: dict[str, str] = {
    "onnx": "onnxruntime",
    "whisper_cpp": "faster_whisper",
    "sherpa_onnx": "sherpa_onnx",
    "qwen_asr": "qwen_asr",
}


def runtime_available(spec_: SttEngineSpec) -> tuple[bool, str]:
    """Check whether the Python runtime needed to execute this STT model is installed."""
    import importlib.util

    module = _RUNTIME_MODULES.get(spec_.runtime, "")
    if not module:
        return True, ""
    if importlib.util.find_spec(module) is not None:
        return True, ""
    return False, t("Çalışma zamanı paketi kurulu değil: {pkg}", pkg=module)


def matches_language_filter(spec_: SttEngineSpec, lang_filter: str) -> bool:
    """Return True if the STT model supports the requested UI filter ('ALL', 'tr', 'en')."""
    normalized = (lang_filter or "ALL").strip().lower()
    if normalized in ("all", ""):
        return True
    return normalized in spec_.languages
