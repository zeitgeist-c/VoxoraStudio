"""Ahenk Cep (CPU) and Ahenk TTS (VoxCPM2 Turkish LoRA, CUDA) adapters."""
from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable

import numpy as np

log = logging.getLogger(__name__)

__all__ = [
    "AhenkCepAdapter",
    "AhenkTtsAdapter",
    "SAMPLE_RATE",
    "CEP_REPO_ID",
    "TTS_REPO_ID",
]

SAMPLE_RATE = 48_000
CEP_REPO_ID = "ozgurguler/ahenk-cep-tr"
TTS_REPO_ID = "ozgurguler/ahenk-tts-tr"


class AhenkCepAdapter:
    """``ozgurguler/ahenk-cep-tr`` student model adapter (CPU, 48 kHz)."""

    accepts_speed = False
    single_language = True

    def __init__(
        self,
        status_callback: Callable[[str], None] | None = None,
        device: str = "cpu",
    ):
        self._status_callback = status_callback
        self._device = device
        self.device_name = device
        self.sample_rate = SAMPLE_RATE
        self._model = None

    def _status(self, message: str) -> None:
        log.info(message)
        if self._status_callback:
            self._status_callback(message)

    def load(self):
        if self._model is not None:
            return self
        from app import model_manager

        root = model_manager.weights_dir("ahenk_cep")
        student = root / "student.pt"
        decoder = root / "decoder.pt"
        module_path = root / "ahenk_cep.py"
        if not (student.is_file() and decoder.is_file() and module_path.is_file()):
            raise RuntimeError(
                "Ahenk Cep model ağırlıkları bulunamadı. "
                "Ayarlar ▸ Modeller bölümünden indirebilirsiniz."
            )
        root_str = str(root)
        if root_str not in sys.path:
            sys.path.insert(0, root_str)
        try:
            from ahenk_cep import AhenkCep
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Ahenk Cep motor dosyaları kurulu değil. "
                "Ayarlar ▸ Modeller bölümünden indirebilirsiniz."
            ) from exc

        self._status("Ahenk Cep modeli yükleniyor…")
        self._model = AhenkCep(str(student), str(decoder))
        self._status("Ahenk Cep hazır.")
        return self

    def synthesize(
        self,
        text: str,
        language_id=None,
        exaggeration=None,
        cfg_weight=None,
        audio_prompt_path=None,
        temperature=None,
        repetition_penalty=None,
        min_p=None,
        top_p=None,
        speed: float = 1.0,
        style: str | None = None,
        **kwargs,
    ) -> np.ndarray:
        if self._model is None:
            self.load()
        call_kwargs = {"style": style} if style else {}
        audio, sr = self._model.say(text, **call_kwargs)
        if sr:
            self.sample_rate = int(sr)
        return np.asarray(audio, dtype=np.float32).reshape(-1)


class AhenkTtsAdapter:
    """``ozgurguler/ahenk-tts-tr`` (VoxCPM2 + Turkish LoRA) adapter (CUDA only)."""

    accepts_speed = False
    single_language = True

    def __init__(
        self,
        status_callback: Callable[[str], None] | None = None,
        device: str = "cuda",
        cfg_value: float = 2.0,
        inference_timesteps: int = 10,
    ):
        self._status_callback = status_callback
        self._device = device
        self.device_name = device
        self.sample_rate = SAMPLE_RATE
        self._cfg_value = float(cfg_value)
        self._timesteps = int(inference_timesteps)
        self._model = None

    def _status(self, message: str) -> None:
        log.info(message)
        if self._status_callback:
            self._status_callback(message)

    def load(self):
        if self._model is not None:
            return self
        from app import model_manager

        if self._device != "cuda":
            raise RuntimeError(
                "Ahenk TTS (VoxCPM2 TR) yalnız NVIDIA ekran kartı olan bilgisayarlarda çalışır."
            )
        base_root = model_manager.weights_dir("voxcpm2")
        lora_root = model_manager.weights_dir("ahenk_tts")
        lora_cfg_path = lora_root / "lora_config.json"
        lora_weights_path = lora_root / "lora_weights.safetensors"
        if not base_root.is_dir():
            raise RuntimeError(
                "Ahenk TTS için taban VoxCPM2 model ağırlıkları bulunamadı. "
                "Önce Modeller bölümünden VoxCPM2 indirin."
            )
        if not (lora_cfg_path.is_file() and lora_weights_path.is_file()):
            raise RuntimeError(
                "Ahenk TTS LoRA ağırlıkları bulunamadı. "
                "Ayarlar ▸ Modeller bölümünden indirebilirsiniz."
            )
        try:
            from voxcpm import VoxCPM
            from voxcpm.model.voxcpm import LoRAConfig
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Ahenk TTS motor dosyaları kurulu değil (voxcpm). "
                "Ayarlar ▸ Modeller bölümünden indirebilirsiniz."
            ) from exc

        cfg_data = json.loads(lora_cfg_path.read_text(encoding="utf-8"))
        lora_cfg = LoRAConfig(**cfg_data)
        self._status("Ahenk TTS (VoxCPM2 TR LoRA) CUDA üzerinde yükleniyor…")
        self._model = VoxCPM.from_pretrained(
            str(base_root),
            load_denoiser=False,
            optimize=True,
            device=self._device,
            lora_config=lora_cfg,
            lora_weights_path=str(lora_weights_path),
        )
        tts_model = getattr(self._model, "tts_model", None)
        sr = getattr(tts_model, "sample_rate", None)
        if sr:
            self.sample_rate = int(sr)
        self._status("Ahenk TTS hazır.")
        return self

    def synthesize(
        self,
        text: str,
        language_id=None,
        exaggeration=None,
        cfg_weight=None,
        audio_prompt_path=None,
        temperature=None,
        repetition_penalty=None,
        min_p=None,
        top_p=None,
        speed: float = 1.0,
        **kwargs,
    ) -> np.ndarray:
        if self._model is None:
            self.load()
        wav = self._model.generate(
            text,
            cfg_value=self._cfg_value,
            inference_timesteps=self._timesteps,
        )
        return np.asarray(wav, dtype=np.float32).reshape(-1)
