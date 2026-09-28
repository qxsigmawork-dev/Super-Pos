from __future__ import annotations

import io
import json
import logging
import re
import threading
import time
import wave
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal, Slot

from services.ai_base_service import get_active_gemini_model

logger = logging.getLogger(__name__)
_ACTIVE_MODEL_CACHE: str | None = None


def _clean_model_name(model_name: Any) -> str:
    """Normalize model resource names returned by the Gemini API."""
    cleaned = str(model_name or "").strip()
    while cleaned.startswith("models/"):
        cleaned = cleaned[len("models/"):]
    return cleaned


def resolve_active_model(client: Any) -> str:
    """Resolve and cache the first live generateContent-capable Flash model."""
    global _ACTIVE_MODEL_CACHE
    if _ACTIVE_MODEL_CACHE:
        return _ACTIVE_MODEL_CACHE

    fallback_candidates = [
        "gemini-3.6-flash",
        "gemini-2.5-flash",
        "gemini-1.5-flash",
        "gemini-2.0-flash",
        "gemini-1.5-pro",
    ]
    try:
        live_models = list(client.models.list())
    except Exception as exc:
        logger.warning("Gemini model discovery failed: %s", exc)
        live_models = []

    supported_models = []
    for model in live_models:
        name = _clean_model_name(getattr(model, "name", model))
        methods = getattr(model, "supported_generation_methods", []) or []
        if name and (not methods or "generateContent" in methods):
            supported_models.append(name)

    if supported_models:
        flash_models = [name for name in supported_models if "flash" in name.lower()]
        _ACTIVE_MODEL_CACHE = (flash_models or supported_models)[0]
    else:
        _ACTIVE_MODEL_CACHE = fallback_candidates[0]
    return _ACTIVE_MODEL_CACHE


def clean_pakistani_bookstore_speech(text: str) -> str:
    """Normalize Pakistani bookstore voice patterns and common Google STT alias errors."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""

    cleaned = re.sub(r"\b(?:achcha\s+)?(?:gemini|suno\s+gemini|gemini\s+ji|gemini\s+bhai)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:quantity|qty)\s+(?:match|matche|metch)\b", "Math", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:match|matche|metch)\b", "Math", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:tarjuma|tarjama|quran|quran\s+shareef)\b", "Tarjuma tul Quran", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:pak\s+study|pakistan\s+study|mutalia|mutaliah)\b", "Pak Study", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:bio|baloji|bio\s+logy)\b", "Biology", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:phy|fijiks|physics)\b", "Physics", cleaned, flags=re.IGNORECASE)

    class_aliases = {
        r"\b(?:gyarahavin|gyarveen|11vi|class\s*11|11th)\b": "11",
        r"\b(?:dasvin|dasveen|das|10vi|class\s*10|10th)\b": "10",
        r"\b(?:barahvin|barveen|barhveen|12vi|class\s*12|12th)\b": "12",
        r"\b(?:nauveen|naveen|naween|9vi|class\s*9|9th)\b": "9",
    }
    for pattern, replacement in class_aliases.items():
        cleaned = re.sub(pattern, replacement, cleaned, flags=re.IGNORECASE)

    cleaned = re.sub(r"\b(?:to|too)\s+(?:quantity|qty)\b", "2 quantity", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:quantity|qty)\s+(?:to|too)\b", "quantity 2", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:quantity|qty)\s+for\b", "quantity 4", cleaned, flags=re.IGNORECASE)

    solid_repeated = [
        (r"\b(panch|paanch)\s+\1\b", "5"),
        (r"\b(do)\s+\1\b", "2"),
        (r"\b(teen)\s+\1\b", "3"),
        (r"\b(chaar|char)\s+\1\b", "4"),
        (r"\b(das)\s+\1\b", "10"),
    ]
    for pattern, replacement in solid_repeated:
        cleaned = re.sub(pattern, replacement, cleaned, flags=re.IGNORECASE)

    cleaned = re.sub(r"\b(?:yaar|bhai|sun|suno|dekho|ye\s+dekho|theek\s+hai|ji|haan|ok|okay)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:fir|phir|uske\s+(?:bad|baad|sath)|tab|tabhi|aur\s+aur)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def normalize_urdu_voice_query(text: str) -> str:
    """Normalize speech homophones, English/Roman Urdu numbers, and fillers."""
    normalized = clean_pakistani_bookstore_speech(str(text or "").strip().lower())
    if not normalized:
        return ""

    # Correct common Google STT homophones before converting number words.
    normalized = re.sub(r"\b(quantity|qty)\s+(?:to|too)\b", r"\1 2", normalized)
    normalized = re.sub(r"\b(?:to|too)\s+(quantity|qty)\b", r"2 \1", normalized)
    normalized = re.sub(r"\bquantity\s+for\b", "quantity 4", normalized)

    # Apply ordinals before quantity words so parts such as "das" in "dasveen"
    # are not converted independently.
    ordinal_replacements = {
        "barahvin": "12", "barveen": "12", "barhveen": "12", "second year": "12",
        "gyarahvin": "11", "gyarveen": "11", "first year": "11",
        "dasvin": "10", "dasveen": "10", "matric": "10",
        "nauveen": "9", "naveen": "9", "naween": "9",
        "aathveen": "8", "satveen": "7", "chathi": "6", "panchveen": "5",
    }
    quantity_replacements = {
        "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
        "ten": "10", "ek": "1", "ik": "1", "do": "2", "teen": "3",
        "chaar": "4", "paanch": "5", "chhe": "6", "saat": "7",
        "aath": "8", "nau": "9", "das": "10", "darjan": "12", "dozen": "12",
    }
    for phrase, replacement in ordinal_replacements.items():
        normalized = re.sub(rf"\b{re.escape(phrase)}\b", replacement, normalized)
    for phrase, replacement in quantity_replacements.items():
        normalized = re.sub(rf"\b{re.escape(phrase)}\b", replacement, normalized)

    # Filter transition phrases and shopkeeper side-talk
    transition_patterns = [
        r"\b(?:fir|phir|uske\s+(?:bad|sath|baad)|tab|tabhi|aur\s+aur|ye\s+le|ye\s+suno)\b",
        r"\b(?:yar|bhai|sun|suno|dekho|ye\s+dekho|dekhiye|theek\s+hai)\b",
    ]
    for pattern in transition_patterns:
        normalized = re.sub(pattern, " ", normalized, flags=re.IGNORECASE)

    repeated_qty_patterns = {
        r"\b(panch|paanch)\s+\1\b": "5",
        r"\b(do)\s+\1\b": "2",
        r"\b(teen)\s+\1\b": "3",
        r"\b(chaar|char)\s+\1\b": "4",
        r"\b(das)\s+\1\b": "10",
    }
    for pattern, replacement in repeated_qty_patterns.items():
        normalized = re.sub(pattern, replacement, normalized, flags=re.IGNORECASE)

    filler_patterns = [
        r"\b(?:bus|bas|ki|ka|ke|class|number|no|adad|chahiye|bhai)\b",
        r"\b(?:le\s+aao|daal\s+do)\b",
    ]
    for pattern in filler_patterns:
        normalized = re.sub(pattern, " ", normalized)

    normalized = re.sub(r"\baur\b", " and ", normalized)
    normalized = re.sub(r"[^a-z0-9&,\s]", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def filter_orphan_numbers(text: str) -> str:
    """Remove standalone numbers that don't correlate with product names."""
    # Keep numbers only if they're adjacent to known subjects or keywords
    known_subjects = r"(?:math|maths|physics|phy|chemistry|chem|urdu|english|computer|bio|biology|science|history|geography|islamiat|quran)"
    # Keep: numbers adjacent to subjects, numbers in ranges, numbers with context
    # Remove: completely isolated number sequences like "20 80"
    words = text.split()
    filtered = []
    for i, word in enumerate(words):
        if word.isdigit():
            # Keep if adjacent to subject or following a quantity word
            prev_match = i > 0 and re.search(known_subjects, words[i - 1], re.IGNORECASE)
            next_match = i < len(words) - 1 and re.search(known_subjects, words[i + 1], re.IGNORECASE)
            prev_qty = i > 0 and words[i - 1] in ["quantity", "qty"]
            if prev_match or next_match or prev_qty:
                filtered.append(word)
            # else: skip orphan number
        else:
            filtered.append(word)
    return " ".join(filtered).strip()


def extract_subject_and_class(text: str) -> list[dict[str, Any]]:
    """Extract known subjects and class numbers as fail-safe fallback."""
    text = str(text or "").lower().strip()
    if not text:
        return []

    # Known subjects for bookstore
    subjects = {
        "urdu": "Urdu", "english": "English", "math": "Math", "maths": "Math",
        "physics": "Physics", "phy": "Physics", "chemistry": "Chemistry",
        "chem": "Chemistry", "computer": "Computer", "bio": "Biology",
        "biology": "Biology", "science": "Science", "history": "History",
        "geography": "Geography", "islamiat": "Islamiat", "quran": "Quran",
    }
    
    class_numbers = ["9", "10", "11", "12"]
    
    items = []
    # Find all subject+class combinations
    for subject_key, subject_label in subjects.items():
        for class_num in class_numbers:
            # Pattern: "subject class" or "class subject"
            patterns = [
                rf"\b{subject_key}\s+{class_num}\b",
                rf"\b{class_num}\s+{subject_key}\b",
            ]
            for pattern in patterns:
                if re.search(pattern, text, re.IGNORECASE):
                    items.append({"item_query": f"{subject_label} {class_num}", "quantity": 1.0})
    
    # Remove duplicates
    seen = set()
    unique = []
    for item in items:
        key = item["item_query"].lower()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    
    return unique



try:
    from google import genai
    from google.genai import types
except Exception:  # pragma: no cover - dependency may be absent
    genai = None
    types = None

try:
    from google.api_core.exceptions import NotFound
except Exception:  # pragma: no cover - google-api-core may be absent
    class NotFound(Exception):
        pass

try:
    import numpy as np
except Exception:  # pragma: no cover - dependency may be absent
    np = None

try:
    import sounddevice as sd
except Exception:  # pragma: no cover - dependency may be absent
    sd = None

class VoiceCommandThread(QObject):
    """Worker that records a manually stopped voice order and parses it."""

    status_changed = Signal(str)
    audio_level_changed = Signal(float)
    commands_detected = Signal(dict)
    transcription_ready = Signal(str)
    error_occurred = Signal(str)
    finished = Signal()
    mic_ready = Signal()  # Emitted when hardware mic starts actively recording
    _start_requested = Signal()
    _stop_requested = Signal()

    def __init__(
        self,
        gemini_api_key: str = "",
        catalog_context: str = "",
        parent=None,
        transcription_only: bool = False,
        silence_timeout: float = 1.2,
        listen_timeout: float = 5.0,
        phrase_time_limit: float = 10.0,
    ):
        super().__init__(parent)
        self.setObjectName("VoiceAudioWorker")
        self.api_key = str(gemini_api_key or "").strip()
        self.catalog_context = str(catalog_context or "").strip()
        self.transcription_only = transcription_only
        self.silence_timeout = max(0.1, float(silence_timeout))
        self.listen_timeout = max(0.1, float(listen_timeout))
        self.phrase_time_limit = max(0.1, float(phrase_time_limit))
        self.samplerate = 16000
        self.frames: list[Any] = []
        self.stream = None
        self._frames_lock = threading.Lock()
        self._recording = False
        self._is_hardware_ready = False
        self._recording_started_at: float | None = None
        self._speech_started_at: float | None = None
        self._last_speech_at: float | None = None
        self._auto_stop_requested = False
        self._no_speech_detected = False
        self._start_requested.connect(self._start_recording_impl)
        self._stop_requested.connect(
            self._stop_and_process_impl,
            Qt.ConnectionType.QueuedConnection,
        )

    def start_recording(self) -> None:
        self._start_requested.emit()

    def stop_and_process(self) -> None:
        self._stop_requested.emit()

    @Slot()
    def _start_recording_impl(self) -> None:
        try:
            if sd is None or np is None:
                raise RuntimeError("sounddevice and numpy are required for voice recording.")
            with self._frames_lock:
                self.frames.clear()
            self._is_hardware_ready = False  # Reset hardware ready flag
            self._recording_started_at = time.monotonic()
            self._speech_started_at = None
            self._last_speech_at = None
            self._auto_stop_requested = False
            self._no_speech_detected = False
            self._recording = True
            self.stream = sd.InputStream(
                samplerate=16000,
                channels=1,
                dtype="int16",
                callback=self.audio_callback,
            )
            self.stream.start()
            self.status_changed.emit("Listening...")
        except Exception as exc:
            self._recording = False
            self.error_occurred.emit(f"Voice recording failed: {exc}")
            self.finished.emit()

    def audio_callback(self, indata, frames, time_info, status) -> None:
        if status:
            self.status_changed.emit(str(status))
        if not self._recording:
            return

        now = time.monotonic()
        audio = np.asarray(indata, dtype=np.float32)
        rms_level = float(np.sqrt(np.mean(np.square(audio)))) if audio.size else 0.0
        speech_detected = rms_level >= 350.0

        # Hardware handshake: emit mic_ready only after the input contains speech-level audio.
        if not self._is_hardware_ready and speech_detected:
            self._is_hardware_ready = True
            self.mic_ready.emit()
        with self._frames_lock:
            self.frames.append(indata.copy())
        volume = float(np.linalg.norm(indata) * 10)
        self.audio_level_changed.emit(max(0.0, min(100.0, volume)))

        if speech_detected:
            if self._speech_started_at is None:
                self._speech_started_at = now
            self._last_speech_at = now

        stop_reason = None
        if self._speech_started_at is None:
            if self._recording_started_at is not None and now - self._recording_started_at >= self.listen_timeout:
                stop_reason = "no_speech"
        elif now - self._speech_started_at >= self.phrase_time_limit:
            stop_reason = "phrase_limit"
        elif self._last_speech_at is not None and now - self._last_speech_at >= self.silence_timeout:
            stop_reason = "silence"

        if stop_reason and not self._auto_stop_requested:
            self._auto_stop_requested = True
            self._no_speech_detected = stop_reason == "no_speech"
            if not self._no_speech_detected:
                self.status_changed.emit("Speech ended; processing...")
            self._stop_requested.emit()

    @Slot()
    def _stop_and_process_impl(self) -> None:
        if not self._recording:
            return
        self._recording = False
        try:
            if self.stream is not None:
                self.stream.stop()
                self.stream.close()
                self.stream = None
            if self._no_speech_detected:
                raise RuntimeError(
                    f"No speech detected within {self.listen_timeout:g} seconds. Please try again."
                )
            with self._frames_lock:
                frames = list(self.frames)
            if not frames:
                raise RuntimeError("No audio was recorded.")
            wav_buffer = self._to_wav_buffer(np.concatenate(frames, axis=0))
            audio_bytes = wav_buffer.getvalue()
            self.status_changed.emit("Understanding complete voice order...")
            if genai is None or types is None:
                raise RuntimeError("google-genai SDK is required for voice recognition.")
            if not self.api_key:
                raise RuntimeError("Gemini API key is missing.")

            client = genai.Client(api_key=self.api_key)
            audio_part = types.Part.from_bytes(data=audio_bytes, mime_type="audio/wav")
            if self.transcription_only:
                prompt = (
                    "Transcribe the complete recording exactly as spoken. "
                    "Write Urdu and Roman Urdu in Latin/Roman letters, keep English words in English, "
                    "and return only the transcription with no explanation."
                )
                self.status_changed.emit("Converting speech to text...")
                response = self._generate_with_model_retry(
                    client,
                    contents=[audio_part, prompt],
                    config=types.GenerateContentConfig(temperature=0.0),
                )
                transcript = str(getattr(response, "text", "") or "").strip()
                if not transcript:
                    raise RuntimeError("Speech could not be transcribed. Please try again.")
                self.transcription_ready.emit(transcript)
                self.status_changed.emit("Speech transcribed")
                return

            prompt = (
                "Listen carefully to the ENTIRE audio recording from start to end.\n"
                "The shopkeeper may dictate 1 to 50 items in a continuous flow.\n"
                "Extract EVERY SINGLE mentioned item and its quantity into the JSON items array.\n"
                "Use this sequence: [Quantity] [Subject/Item] [Class Number].\n"
                "Match against the provided real shop stock catalog if available, returning its product_id "
                "and exact catalog name as matched_name.\n"
                "MEDIUM RULES:\n"
                "- 'english medium', 'eng medium', 'e medium', or 'e m' means E/M; select names such as 'PTB Math 12 E/M'.\n"
                "- 'urdu medium' or 'u medium' means U/M; select U/M when present, otherwise the default title without E/M.\n"
                "FEW-SHOT MEDIUM EXAMPLES:\n"
                "- '2 math number 12 english medium' -> matched_name 'PTB Math 12 E/M', quantity 2.0.\n"
                "- '1 physics number 11 urdu medium' -> matched_name 'PTB Physics 11', quantity 1.0.\n"
                "- '3 biology number 9 e m' -> matched_name 'PTB Biology 9 E/M', quantity 3.0.\n"
                "Ignore conversational filler and return ONLY valid JSON in this schema: "
                '{"raw_text":"", "items":[{"product_id":null,"matched_name":"",'
                '"item_query":"", "quantity":1.0}]}\n'
            )
            if self.catalog_context:
                prompt += f"REAL SHOP STOCK CATALOG:\n{self.catalog_context}\n"
            try:
                response = self._generate_with_model_retry(
                    client,
                    contents=[audio_part, prompt],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json", temperature=0.0
                    ),
                )
            except Exception as exc:
                logger.error("Gemini audio models unavailable; using offline parser: %s", exc)
                self.commands_detected.emit(self._parse_locally_regex(""))
                self.status_changed.emit("Offline parser ready")
                return
            command = self._parse_gemini_response(response.text)
            self.commands_detected.emit(command)
            self.status_changed.emit("Command ready")
        except Exception as exc:
            self.error_occurred.emit(f"Voice command failed: {exc}")
        finally:
            self.audio_level_changed.emit(0.0)
            self.finished.emit()

    def _to_wav_buffer(self, audio: Any) -> io.BytesIO:
        """Wrap sounddevice's int16 mono buffer in a seekable WAV stream."""
        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(np.dtype("int16").itemsize)
            wav_file.setframerate(self.samplerate)
            wav_file.writeframes(np.asarray(audio, dtype=np.int16).tobytes())
        wav_buffer.seek(0)
        return wav_buffer

    @staticmethod
    def _is_not_found_error(exc: Exception) -> bool:
        return isinstance(exc, NotFound) or "404" in str(exc) or "not_found" in str(exc).lower()

    def _generate_with_model_retry(self, client: Any, contents: Any, config: Any) -> Any:
        candidates = [
            resolve_active_model(client),
            "gemini-3.6-flash",
            "gemini-2.5-flash",
            "gemini-1.5-flash",
            "gemini-2.0-flash",
            "gemini-1.5-pro",
        ]
        seen = set()
        last_error = None
        for active_model in candidates:
            active_model = _clean_model_name(active_model)
            if not active_model or active_model in seen:
                continue
            seen.add(active_model)
            print(f"✅ Connected to Gemini Model: {active_model}")
            try:
                return client.models.generate_content(
                    model=active_model, contents=contents, config=config
                )
            except Exception as exc:
                last_error = exc
                if not self._is_not_found_error(exc):
                    raise
                logger.warning("Gemini model %s returned 404; trying next model: %s", active_model, exc)
        raise RuntimeError(f"All Gemini models failed: {last_error}")

    def _get_working_model_name(self, client: Any) -> str:
        """Prefer the first live Gemini model that supports generateContent, and cache it for the session."""
        cached = getattr(self, "_cached_working_model_name", None)
        if cached:
            return cached
        chosen = resolve_active_model(client)
        self._cached_working_model_name = chosen
        logger.info("Selected working Gemini model: %s", chosen)
        return chosen

    def _discover_available_models(self) -> list[str]:
        """Backward-compatible alias returning a sorted candidate list for retries."""
        try:
            if genai is None:
                return []
            client = genai.Client(api_key=self.api_key)
            return [self._get_working_model_name(client)]
        except Exception as exc:
            logger.warning("Failed to discover models dynamically: %s", exc)
            return []

    def _parse_locally_regex(self, text: str) -> dict[str, Any]:
        """Offline rule-based regex parser for stationery items when API is unavailable."""
        if not text:
            return {"raw_text": "", "items": []}

        text = normalize_urdu_voice_query(text)
        # Remove orphan numbers that don't correlate with products
        text = filter_orphan_numbers(text)
        
        boundary_items = self._parse_offline_subject_boundaries(text)
        if boundary_items:
            return {"raw_text": text.strip(), "items": boundary_items}

        # Filler words and phrases to remove (Urdu and English)
        filler_patterns = [
            r"\b(achcha|acha|chal|bus|bas|ki|ka|ke|class|number|no\.)\b",
            r"\b(haan|ji|ok|okay|yes|no|please|barah-e-karam)\b",
            r"\b(ek|do|teen|char|paanch|quantity|qty|number\s+of)\b(?=\s+\d)",  # quantity markers
        ]

        cleaned = text.strip()
        # Remove punctuation at end of items
        cleaned = re.sub(r"[.,!?;:]", "", cleaned)

        # Try to extract items with quantity patterns
        items = []

        # Pattern 1: "product_name quantity X" or "X product_name"
        # Examples: "blue pen quantity 5", "5 blue pens", "10 notebooks"
        quantity_patterns = [
            r"([a-zA-Z]+(?:\s+[a-zA-Z]+)*\s+\d+)\s+(\d+)$",
            r"(\d+)\s+([a-zA-Z0-9\s]+?)(?:\s+(?:quantity|qty|no|pieces?))?(?:\s+and|\s*,|$)",
            r"([a-zA-Z0-9\s]+?)\s+(?:quantity|qty|no\.|pieces?)\s+(\d+)(?:\s+and|\s*,|$)",
        ]

        text_for_extraction = cleaned
        for pattern in quantity_patterns:
            matches = re.finditer(pattern, text_for_extraction, re.IGNORECASE)
            for match in matches:
                groups = match.groups()
                if len(groups) == 2:
                    # Determine which is product, which is quantity
                    first, second = groups
                    if first.isdigit():
                        qty_str, product = first, second
                    else:
                        product, qty_str = first, second

                    product = product.strip().lower()
                    # Skip filler-only matches
                    if not product or len(product) < 2:
                        continue

                    # Remove filler words from product
                    for filler in filler_patterns:
                        product = re.sub(filler, "", product, flags=re.IGNORECASE)
                    product = re.sub(r"\s+", " ", product).strip()

                    if product:
                        try:
                            qty = float(qty_str)
                            if qty > 0:
                                items.append({"item_query": product, "quantity": qty})
                        except (ValueError, TypeError):
                            pass

        # Pattern 2: Single items without explicit quantity (default to 1.0)
        # Examples: "blue pen and green notebook", "PTB physics"
        if not items:
            # Split on 'and' or comma
            item_parts = re.split(r"\s+and\s+|,|&", cleaned, flags=re.IGNORECASE)
            for part in item_parts:
                part = part.strip().lower()
                # Remove filler words
                for filler in filler_patterns:
                    part = re.sub(filler, "", part, flags=re.IGNORECASE)
                part = re.sub(r"\s+", " ", part).strip()

                # Filter out short/meaningless items
                if part and len(part) > 2 and not part.isdigit():
                    items.append({"item_query": part, "quantity": 1.0})

        # Remove duplicates while preserving order
        seen = set()
        unique_items = []
        for item in items:
            query = item["item_query"].lower()
            if query not in seen:
                seen.add(query)
                unique_items.append(item)

        # Fail-safe: if no items found or all are too short, try keyword boundary scanner
        if not unique_items or all(len(i.get("item_query", "")) < 3 for i in unique_items):
            fallback_items = extract_subject_and_class(text)
            if fallback_items:
                return {"raw_text": " and ".join(i["item_query"] for i in fallback_items), "items": fallback_items}

        logger.info(
            "Offline regex parser extracted %d items from: %s",
            len(unique_items),
            text,
        )
        return {"raw_text": text.strip(), "items": unique_items}

    @staticmethod
    def _parse_offline_subject_boundaries(text: str) -> list[dict[str, Any]]:
        """Split continuous subject commands into clean product queries."""
        subject_pattern = (
            r"\b(computer\s+science|math(?:ematics)?|physics|chemistry|"
            r"urdu|english|biology|bio|register|pen)\b"
        )
        boundaries = list(re.finditer(subject_pattern, text, re.IGNORECASE))
        if len(boundaries) < 2:
            return []

        items = []
        for index, boundary in enumerate(boundaries):
            segment_end = boundaries[index + 1].start() if index + 1 < len(boundaries) else len(text)
            segment = text[boundary.start():segment_end].strip()
            subject = re.sub(r"\s+", " ", boundary.group(1).lower())
            class_match = re.search(r"\b(5|6|7|8|9|10|11|12)\b", segment)
            quantity_matches = re.findall(r"\b(?:quantity|qty)\s+(\d+)\b", segment)
            prefix = text[:boundary.start()].strip() if index == 0 else ""
            prefix_quantity = re.search(r"(?:^|\band\s+)(\d+)\s*$", prefix)
            quantity = float(quantity_matches[-1]) if quantity_matches else (
                float(prefix_quantity.group(1)) if prefix_quantity else 1.0
            )

            query = subject
            if class_match:
                query = f"{query} {class_match.group(1)}"
            if query and quantity > 0:
                items.append({"item_query": query, "quantity": quantity})
        return items

    def _extract_conversational_items(self, text: str) -> dict[str, Any]:
        """Resolve the working Gemini model dynamically and fall back to local subject extraction."""
        cleaned_text = normalize_urdu_voice_query(text)
        cleaned_text = re.sub(
            r"\b(?:karo|kar\s+do|daal\s+do|likho|likh\s+do|wrong|theek\s+hai|bus|bas)\b",
            " ",
            cleaned_text,
            flags=re.IGNORECASE,
        )
        cleaned_text = re.sub(r"\s+", " ", cleaned_text).strip()

        candidate_models: list[str] = []
        try:
            if genai is not None and self.api_key:
                client = genai.Client(api_key=self.api_key)
                resolved_model = self._get_working_model_name(client)
                if resolved_model:
                    candidate_models.append(resolved_model)
        except Exception as exc:  # pragma: no cover - SDK may differ slightly by release
            logger.warning("Dynamic Gemini model resolution failed: %s", exc)

        candidate_models += [
            "gemini-3.6-flash",
            "gemini-2.5-flash",
            "gemini-1.5-flash",
            "gemini-2.0-flash",
            "gemini-1.5-pro",
        ]
        candidate_models = list(dict.fromkeys(model for model in candidate_models if model))

        last_error = None
        for model_name in candidate_models:
            for attempt in range(3):
                try:
                    return self._extract_command(cleaned_text, model_name)
                except NotFound as exc:
                    logger.warning(
                        "Gemini model %s returned 404; trying next model: %s",
                        model_name,
                        exc,
                    )
                    break
                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "Gemini model %s attempt %d failed: %s",
                        model_name,
                        attempt + 1,
                        exc,
                    )
                    if attempt < 2:
                        time.sleep(2 ** attempt)

        logger.error(
            "All Gemini voice models failed (last error: %s); falling back to local subject parse",
            last_error,
        )
        return self._parse_local_subject_split(cleaned_text)

    def _parse_with_gemini_503_guard(self, text: str) -> dict[str, Any]:
        """Backward-compatible wrapper for the dynamic conversational parser."""
        return self._extract_conversational_items(text)

    def _parse_local_subject_split(self, text: str) -> dict[str, Any]:
        """Local fallback that splits multi-item subject phrases with class numbers and quantities."""
        if not text:
            return {"raw_text": "", "items": []}

        text = re.sub(r"\b(?:karo|kar\s+do|daal\s+do|likho|likh\s+do|wrong|theek\s+hai|bus|bas)\b", " ", text, flags=re.IGNORECASE)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return {"raw_text": "", "items": []}

        subject_map = {
            "math": "Math",
            "maths": "Math",
            "computer science": "Computer Science",
            "computer": "Computer Science",
            "physics": "Physics",
            "urdu": "Urdu",
            "english": "English",
            "chemistry": "Chemistry",
            "biology": "Biology",
            "bio": "Biology",
            "tarjuma tul quran": "Tarjuma tul Quran",
            "tarjuma": "Tarjuma tul Quran",
            "quran": "Tarjuma tul Quran",
            "pak study": "Pak Study",
        }

        items: list[dict[str, Any]] = []
        segments = re.split(r"\s+(?:and|aur)\s+|[,;]|\band\b", text, flags=re.IGNORECASE)
        for segment in segments:
            segment = segment.strip()
            if not segment:
                continue

            # Leading quantity before subject: "1 math 12" => qty 1.0, subject Math 12
            match = re.search(
                r"(?:(?P<qty>\d+(?:\.\d+)?)\s+)?(?P<subject>computer\s+science|computer|maths?|physics|urdu|english|chemistry|biology|bio|tarjuma(?:\s+tul)?\s+quran|quran|pak\s+study)\s*(?:number|class|no\.?|cls)?\s*(?P<class>\d{1,2})?",
                segment,
                flags=re.IGNORECASE,
            )
            if not match:
                continue

            qty = float(match.group("qty") or 1.0)
            subject = match.group("subject").strip().lower()
            class_num = match.group("class")
            canonical_subject = subject_map.get(subject, subject.title())
            item_name = canonical_subject if not class_num else f"{canonical_subject} {class_num}"
            items.append({"item_query": item_name, "quantity": qty})

        if not items:
            # Final fallback to the regex parser
            return self._parse_locally_regex(text)

        unique_items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            key = item["item_query"].lower()
            if key not in seen:
                seen.add(key)
                unique_items.append(item)

        return {"raw_text": text, "items": unique_items}

    def _parse_gemini_response(self, raw_response: str) -> dict[str, Any]:
        """Validate and normalize JSON returned by either text or audio Gemini input."""
        command = self._parse_json(raw_response)
        raw_text = str(command.get("raw_text") or "").strip()
        raw_items = command.get("items")
        if not isinstance(raw_items, list):
            raise ValueError("Gemini did not return a valid item list.")

        items = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            product_id = item.get("product_id")
            exact_name = str(item.get("matched_name") or item.get("exact_name") or "").strip()
            item_query = str(item.get("item_query", "")).strip()
            if exact_name:
                item_query = exact_name
            item_query = re.sub(
                r"\b(?:quantity|qty|to|number|adad)\b", " ", item_query, flags=re.IGNORECASE
            )
            item_query = re.sub(r"\s+", " ", item_query).strip()
            if not item_query and product_id is None:
                continue
            try:
                quantity = float(item.get("quantity", 1.0))
            except (TypeError, ValueError) as exc:
                raise ValueError("Gemini returned an invalid quantity.") from exc
            if quantity <= 0:
                raise ValueError("Quantity must be greater than zero.")
            item_entry = {"item_query": item_query or exact_name, "quantity": quantity}
            if product_id is not None:
                item_entry["product_id"] = int(product_id)
            if exact_name:
                item_entry["exact_name"] = exact_name
            items.append(item_entry)

        if not items:
            raise ValueError("Gemini did not return any products.")
        return {"raw_text": raw_text, "items": items}

    def _extract_command_with_retry(self, recognized_text: str) -> dict[str, Any]:
        """Backward-compatible alias for the guarded Gemini parser."""
        return self._parse_with_gemini_503_guard(recognized_text)

    def _extract_command(self, recognized_text: str, model_name: str) -> dict[str, Any]:
        if genai is None or types is None:
            raise RuntimeError("google-genai SDK is not installed.")
        
        client = genai.Client(api_key=self.api_key)
        catalog_block = ""
        if self.catalog_context:
            catalog_block = (
                "\nHERE IS THE SHOP'S COMPLETE STOCK CATALOG:\n"
                f"{self.catalog_context}\n"
                "MATCH THE USER'S SPOKEN ORDER TO THE EXACT PRODUCT IN THIS CATALOG.\n"
                "When a spoken item matches a catalog item, ALWAYS return that catalog item's exact name as matched_name and its product_id.\n"
            )

        prompt = (
            "You are an AI POS assistant for a Pakistani bookstore.\n"
            "CRITICAL: Filter out ALL conversational noise, casual chit-chat, and filler phrases.\n"
            "Ignore these: 'acha ye bhi daal do', 'chal wo le aa', 'sun bhai', 'theek hai', 'haan', 'ji', 'ok', 'yes', 'no', 'please', etc.\n"
            f"{catalog_block}"
            "Extract ONLY actual stationery items/books with their quantities.\n"
            "Support mixed Roman Urdu and English sentences.\n"
            "SPOKEN SEQUENCE GRAMMAR (apply before catalog matching):\n"
            "- Book Rule: [Quantity] [Subject] number [Class]. Example: '2 math number 12' means quantity 2.0 and item 'Math 12'.\n"
            "- Stationery Rule: [Quantity] [Item Name]. Example: '10 dollar pen' means quantity 10.0 and item 'Dollar Pen'.\n"
            "TRANSITION & SHOPKEEPER SIDE-TALK FILTERING:\n"
            "- Filter transitions: 'fir uske bad', 'uske sath', 'phir', 'tab', 'aur aur' -> discard\n"
            "- Filter side-talk: 'yar ye dekho', 'bhai suno', 'sun', 'dekho', 'theek hai' -> discard\n"
            "- Collapse repeated quantities: 'panch panch' -> qty 5.0, 'do do' -> qty 2.0, 'das das' -> qty 10.0\n"
            "- Remove unattached numbers (e.g., '20 80') that don't correlate to any product in the catalog.\n"
            "PAKISTANI BOOKSTORE PHONETIC CLEANING:\n"
            "- 'match', 'matche', 'metch' -> 'Math'\n"
            "- 'tarjuma', 'tarjama' -> 'Tarjuma tul Quran'\n"
            "- 'pak study', 'mutalia', 'pakistan study' -> 'Pak Study'\n"
            "- 'bio', 'baloji' -> 'Biology'\n"
            "- 'phy', 'fijiks' -> 'Physics'\n"
            "- 'computer science', 'cs', 'comp sc' -> 'computer' / 'PTB Computer'\n"
            "- 'math', 'maths' -> 'mathematics' / 'PTB Math'\n"
            "- 'pak study', 'mutalia' -> 'pakistan studies'\n"
            "- 'chem' -> 'chemistry'\n"
            "DIALECT TRAINING - Pakistani Bookstore Slang:\n"
            "Rule A (Quantity Prefix): 'chal 2 math number 12 de' -> 'Math 12', qty: 2.0\n"
            "Rule B (Class Slang): 'math number 12' or '12 number math' -> 'Math 12', qty: 1.0\n"
            "Rule C (Multi-Item): '3 physics 12 aur 10 signature blue pen' -> [{item: 'Physics 12', qty: 3}, {item: 'Signature Blue Pen', qty: 10}]\n"
            "Rule D (Omit Publisher): Output subject+class ('Math 12') not 'PTB Math 12' so DB can match.\n"
            "Rule E (Aliases): 'maths'='math', 'phy'='physics', 'chem'='chemistry', 'bio'='biology'\n"
            "Rule F (Pakistani Subjects): 'Tarjuma tul Quran', 'PTB Math', 'Urdu', 'English' are valid product names.\n"
            "Speech cleanup: interpret 'quantity to'/'quantity too' as 'quantity 2', "
            "'to quantity'/'too quantity' as '2 quantity', and 'quantity for' as 'quantity 4'.\n"
            "Multi-item boundary examples: \n"
            "- 'math 12 2 quantity to computer science 10 quantity 1' -> [{item_query: 'Math 12', quantity: 2.0}, {item_query: 'Computer Science 10', quantity: 1.0}]\n"
            "- 'do urdu 12 aur 3 english 10' -> [{item_query: 'Urdu 12', quantity: 2.0}, {item_query: 'English 10', quantity: 3.0}]\n"
            "- 'tarjuma tul quran aur ptb math 10' -> [{item_query: 'Tarjuma tul Quran', quantity: 1.0}, {item_query: 'Math 10', quantity: 1.0}]\n"
            "- 'english 10 and urdu 9' -> [{item_query: 'English 10', quantity: 1.0}, {item_query: 'Urdu 9', quantity: 1.0}]\n"
            "Urdu number examples: 'computer science barahvin class ki ek bus' -> "
            "item: 'Computer Science 12', quantity: 1.0\n"
            "'do math barveen aur teen urdu dasveen bus' -> "
            "[{item: 'Math 12', quantity: 2.0}, {item: 'Urdu 10', quantity: 3.0}]\n"
            "Examples: 'PTB Physics 12 quantity 5 and signature blue quantity 10', 'do ptb math 11', 'english 9 and tarjuma tul quran'\n"
            "Default quantity to 1.0 if not explicitly stated.\n"
            "Return ONLY valid JSON matching this exact schema:\n"
            '{"raw_text": "cleaned speech with only product items", "items": ['
            '{"product_id": 101, "exact_name": "PTB Computer Science 12th", "quantity": number}]}\n'
            "Rules:\n"
            "- Always return valid JSON\n"
            "- If NO products detected, return empty items list: {\"raw_text\": \"\", \"items\": []}\n"
            "- item_query may be omitted if product_id and exact_name are supplied; product_id and exact_name are preferred when catalog matches are clear.\n"
            "- item_query must be product-related only, never generic chit-chat or noise\n"
            "- item_query MUST NEVER contain 'quantity', 'qty', 'to', 'number', or 'adad'; include only the clean product name and class.\n"
            "- quantity must be a positive number\n"
            "- Omit publisher/board prefixes (PTB, P.T.B, PCTB, Hamdard, Caravan) from item_query\n"
            "- If a product is found in the catalog, return its exact catalog name in matched_name and its product_id; otherwise use item_query only.\n"
            "- Catalog matching is authoritative: for 'Computer Science number 12', if the catalog contains '[ID: 15] PTB Computer 12', return product_id 15 and matched_name 'PTB Computer 12'.\n"
            f"Original speech: {recognized_text}"
        )
        
        print(f"✅ Connected to Gemini Model: {_clean_model_name(model_name)}")
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0
            )
        )
        raw_text = response.text
        command = self._parse_json(raw_text)
        raw_text = str(command.get("raw_text") or recognized_text).strip()
        raw_items = command.get("items")
        if not isinstance(raw_items, list):
            raise ValueError("Gemini did not return a valid item list.")

        items = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            product_id = item.get("product_id")
            exact_name = str(item.get("matched_name") or item.get("exact_name") or "").strip()
            item_query = str(item.get("item_query", "")).strip()
            if exact_name:
                item_query = exact_name
            item_query = re.sub(
                r"\b(?:quantity|qty|to|number|adad)\b", " ", item_query, flags=re.IGNORECASE
            )
            item_query = re.sub(r"\s+", " ", item_query).strip()
            if not item_query and product_id is None:
                continue
            try:
                quantity = float(item.get("quantity", 1.0))
            except (TypeError, ValueError) as exc:
                raise ValueError("Gemini returned an invalid quantity.") from exc
            if quantity <= 0:
                raise ValueError("Quantity must be greater than zero.")
            item_entry = {"item_query": item_query or exact_name, "quantity": quantity}
            if product_id is not None:
                item_entry["product_id"] = int(product_id)
            if exact_name:
                item_entry["exact_name"] = exact_name
            items.append(item_entry)

        # Fail-safe: if Gemini returned items, but they seem noisy (too short or all orphan numbers),
        # fall back to keyword boundary scanner
        if not items or all(len(i.get("item_query", "")) < 3 for i in items):
            fallback_items = extract_subject_and_class(recognized_text)
            if fallback_items:
                return {"raw_text": " and ".join(i["item_query"] for i in fallback_items), "items": fallback_items}
        
        if not items:
            raise ValueError("Gemini did not return any products.")
        return {"raw_text": raw_text, "items": items}


    def _configure_gemini_client(self):
        """Create the new google-genai Client for content generation."""
        self.api_key = str(self.api_key or "").strip()
        if not self.api_key:
            raise ValueError("Gemini API key is missing.")

        if genai is None:
            raise RuntimeError("google-genai SDK is not installed.")
        
        return genai.Client(api_key=self.api_key), get_active_gemini_model()

    @staticmethod
    def _parse_json(raw_text: str) -> dict[str, Any]:
        cleaned = raw_text.strip()
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
        try:
            value = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise ValueError("Gemini returned invalid command JSON.") from exc
        if not isinstance(value, dict):
            raise ValueError("Gemini command response must be a JSON object.")
        return value


class VoiceService(VoiceCommandThread):
    """Backward-compatible name for the multi-item voice command worker."""
