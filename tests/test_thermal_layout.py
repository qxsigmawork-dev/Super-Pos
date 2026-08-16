from views.thermal_printer import (
    generate_thermal_receipt_html,
    normalize_thermal_layout_settings,
)


def test_thermal_layout_defaults_are_left_aligned_and_use_physical_width() -> None:
    layout = normalize_thermal_layout_settings({"thermal_paper_size": "80mm"})

    assert layout["thermal_paper_width_mm"] == 80.0
    assert layout["thermal_content_width_mm"] == 76.0
    assert layout["thermal_left_margin_mm"] == 0.0
    assert layout["thermal_right_margin_mm"] == 0.0


def test_thermal_layout_clamps_content_inside_paper() -> None:
    layout = normalize_thermal_layout_settings({
        "thermal_paper_width_mm": 80,
        "thermal_content_width_mm": 99,
        "thermal_left_margin_mm": 3,
        "thermal_right_margin_mm": 4,
        "thermal_font_size_pt": 99,
    })

    assert layout["thermal_content_width_mm"] == 73.0
    assert layout["thermal_left_margin_mm"] == 3.0
    assert layout["thermal_right_margin_mm"] == 4.0
    assert layout["thermal_font_size_pt"] == 18.0


def test_html_contains_current_data_and_no_global_border_or_centering() -> None:
    receipt_html = generate_thermal_receipt_html(
        {
            "invoice_no": "PREVIEW-1",
            "customer": "Browser Customer",
            "date": "16-Aug-2026 01:02 PM",
            "items": [{"name": "Long item name that should wrap", "qty": 2, "price": 10, "total": 20}],
            "gross": 20,
            "net": 20,
            "paid_amount": 20,
            "credit_amount": 0,
            "shop_info": {"business_name": "Test Shop", "receipt_footer_notes": "Thanks"},
        },
        {
            "thermal_paper_width_mm": 80,
            "thermal_content_width_mm": 70,
            "thermal_left_margin_mm": 0,
            "thermal_right_margin_mm": 10,
        },
    )

    assert "size: 80mm auto" in receipt_html
    assert "width: 70mm" in receipt_html
    assert "margin-left: 0mm" in receipt_html
    assert "border: 1px solid #ccc" not in receipt_html
    assert "PREVIEW-1" in receipt_html
    assert "Browser Customer" in receipt_html
    assert "LONG ITEM NAME THAT SHOULD WRAP" in receipt_html
    assert "TENDERED" in receipt_html


def test_html_export_is_self_contained() -> None:
    receipt_html = generate_thermal_receipt_html({"invoice_no": "HTML-1", "items": []})

    assert receipt_html.startswith("<!DOCTYPE html>")
    assert "<style>" in receipt_html
    assert "src=\"" not in receipt_html
