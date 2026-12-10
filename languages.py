"""Languages and routes supported by the distributed offline models."""

LANGUAGES = {
    "zh": "简体中文",
    "ja": "日语",
    "ko": "韩语",
    "fr": "法语",
    "en": "英语",
}
CODES_BY_NAME = {label: code for code, label in LANGUAGES.items()}
TESSERACT_LANGUAGES = {"zh": "chi_sim", "ja": "jpn", "ko": "kor", "fr": "fra", "en": "eng"}
DIRECTIONS = tuple(f"{source}-{target}" for source in LANGUAGES for target in LANGUAGES if source != target)
