from services.ai_base_service import get_gemini_model_candidates


def test_default_candidates_prefer_stable_flash_model():
    candidates = get_gemini_model_candidates()
    assert candidates[0] == "gemini-3.7-flash"
    assert "gemini-3.5-flash-lite" in candidates
