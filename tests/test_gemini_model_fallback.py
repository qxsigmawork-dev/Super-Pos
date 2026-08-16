from services.ai_base_service import get_gemini_model_candidates


def test_default_candidates_prefer_stable_flash_model():
    candidates = get_gemini_model_candidates()
    assert candidates[0] == "gemini-1.5-flash"
    assert "gemini-1.5-flash-latest" in candidates
    assert "gemini-1.5-pro" in candidates
