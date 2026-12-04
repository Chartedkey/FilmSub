"""Настройки программы (хранятся в %APPDATA%\\FilmSub\\settings.json)."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field


def app_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    path = os.path.join(base, "FilmSub")
    os.makedirs(path, exist_ok=True)
    return path


@dataclass
class Settings:
    provider: str = "DeepSeek"
    keys: dict = field(default_factory=lambda: {"DeepSeek": "", "OpenRouter": ""})
    models: dict = field(default_factory=lambda: {
        "DeepSeek": "deepseek-v4-pro",
        "OpenRouter": "deepseek/deepseek-v4-pro",
    })
    # Цены DeepSeek ($ за 1 млн токенов) — для оценки стоимости. OpenRouter присылает точную сумму сам.
    price_in: float = 0.435
    price_cached: float = 0.0036
    price_out: float = 0.87
    profanity: str = "asis"        # asis — как в оригинале, soft — смягчать
    strip_sdh: bool = False        # убирать [звуки] и имена говорящих
    analyze_film: bool = True      # предварительный разбор персонажей и терминов
    prompt_style: str = "classic"  # classic — проверенный промпт, new — идиомы + словарь
    use_glossary: bool = True      # пополнять и использовать словарь (только для стиля new)
    compare_size: int = 150        # сколько реплик брать для сравнения стилей
    sync_after: bool = False       # синхронизировать со звуком после перевода
    batch_size: int = 40
    workers: int = 4
    overwrite: bool = False        # устарело: заменено existing_mode
    existing_mode: str = "ask"     # если перевод уже есть: ask / overwrite / alt / skip
    check_updates: bool = True     # проверять обновления при запуске
    detect_voices: bool = False    # экспериментально: пол говорящего по голосу (новый стиль, нужен фильм)
    settings_rev: int = 130        # версия формата настроек (для разовых изменений при обновлении)
    opensubtitles_api_key: str = ""
    openrouter_management_key: str = ""  # только для чтения общего баланса, не для перевода
    review_model: str = ""         # модель OpenRouter для «Оценить перевод»
    save_voice_labels: bool = False  # сохранять Фильм.voices.srt с пометками [м]/[ж] для проверки
    subtitles_dir: str = ""       # скачанные SRT и первоначальные переводы
    reviewed_dir: str = ""        # исправленные переводы
    translation_sources: dict = field(default_factory=dict)  # перевод → исходные субтитры или фильм
    video_map: dict = field(default_factory=dict)  # субтитры → фильм, указанный вручную
    skip_if_russian: bool = True
    encoding: str = "utf-8-sig"    # utf-8-sig (UTF-8 с BOM) или cp1251
    last_dir: str = ""

    @property
    def api_key(self) -> str:
        return self.keys.get(self.provider, "")

    @property
    def model(self) -> str:
        return self.models.get(self.provider, "")


def path_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def source_key(settings: Settings, path: str) -> str:
    return path_key(settings.video_map.get(path_key(path), path))


def remember_translation(settings: Settings, output: str, source: str) -> None:
    settings.translation_sources[path_key(output)] = os.path.abspath(source)


def settings_path() -> str:
    return os.path.join(app_dir(), "settings.json")


def load_settings() -> Settings:
    s = Settings()
    try:
        with open(settings_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            if hasattr(s, k):
                if isinstance(getattr(s, k), dict) and isinstance(v, dict):
                    getattr(s, k).update(v)
                else:
                    setattr(s, k, v)
    except (OSError, ValueError):
        return s
    if int(data.get("settings_rev", 0) or 0) < 130:
        # 1.3.0: определение голосов стало экспериментальным и по умолчанию выключено
        s.detect_voices = False
        s.settings_rev = 130
    return s


def save_settings(s: Settings) -> None:
    tmp = settings_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(asdict(s), f, ensure_ascii=False, indent=2)
    os.replace(tmp, settings_path())
