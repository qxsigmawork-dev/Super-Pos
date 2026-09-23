# Thermal Printer Regression Report

Date: 2026-09-23

## Scope
This report documents the likely causes of the recent 80mm thermal printing regression based on the current printer code paths in the project.

## Summary
The thermal print pipeline appears to be mixing several printer sizing strategies at the same time:

- Qt page geometry is being set in one way
- HTML/CSS width is being set in another way
- the renderer is then scaling the output again
- the result is a document wider than the actual printable width on 80mm paper

This combination makes the right edge clip even when the HTML itself looks mostly correct.

## Likely root causes

### 1) Conflicting page-size configuration
In [services/print_service.py](services/print_service.py), the code sets:

- `receipt_page_size = 80 x 3276 mm`
- then immediately resets `printer.setPageSize(QSizeF(80, 250), QPageSize.Millimeter)`
- then resets `setPageLayout(QPageLayout(... 80 x 250 mm ...))`

This is a strong sign of contradictory layout configuration. The printer ends up with one page size for the document and a different page size for the actual physical page setup. That mismatch can shift or clip content on real paper.

### 2) Hard-coded X scaling expands the content beyond the printer width
In the same file, the code does:

```python
painter.scale(THERMAL_RECEIPT_OUTPUT_X_SCALE, 1.0)
```

with:

```python
THERMAL_RECEIPT_OUTPUT_X_SCALE = 1.45
```

This expands the X-axis by 45%. If the document width is already nearly the paper width, this pushes the print outside the printable area. This is one of the strongest explanations for the right-side clipping seen in the field.

### 3) Document text width is forced to page width but never reduced for a safety margin
The print code does:

```python
document.setTextWidth(width)
```

where `width` comes from the printer page layout or paint area. There is no hard right-side clearance. On thermal printers, the physical printable area is usually slightly smaller than the nominal page width, especially with the Windows spooler and driver margins. That means a near-full-width layout will still clip visually even though it looks correct in HTML/CSS.

### 4) CSS width hints are being ignored by QTextDocument in native spooler mode
The receipt HTML sets widths and tables in CSS, but on real printer output the Qt text engine is ultimately using the printer document geometry. CSS width rules can be ignored or treated loosely when the Qt document is rendered to a physical native printer driver. The native spooler path is therefore not honoring the HTML width exactly, causing full-width content to overflow regardless of the CSS looking correct on screen.

### 5) Mixed Qt APIs / printer backend behavior
There are multiple thermal-printing implementations in the project:

- [services/print_service.py](services/print_service.py)
- [utils/printer.py](utils/printer.py)
- [views/thermal_printer.py](views/thermal_printer.py)
- [utils/hardware_manager.py](utils/hardware_manager.py)

Several of these use different combinations of:

- `QPrinter.PrinterMode.ScreenResolution`
- `QPrinter.PrinterMode.HighResolution`
- `document.setTextWidth(...)`
- `pageRect(...)`
- `paperRect(...)`
- `setFullPage(True)`
- `QPainter.scale(...)`

This inconsistency creates unstable output behavior across printer drivers and Windows print spooler setups.

## Why the right edge is being cut off
The receipt content likely ends up wider than the actual printable width because of this sequence:

1. HTML creates a near-full-width layout
2. Qt document width is set to the page width
3. a 1.45x X-scaling is applied by the painter
4. printer driver subtracts its real margin / printable region
5. the final output exceeds physical 80mm width and the right side is clipped

This matches the symptom: the header and totals appear correct on the left but letters at the far right disappear, especially in long strings such as shop names and numeric totals.

## Most likely regression trigger
The most probable regression was introduced when a developer added a larger X scaling factor and/or a second page-layout configuration while keeping the old CSS width logic. This combination creates an output path where the page is technically set to 80mm, but the drawn content is being expanded beyond the actual printer drawable area.

## Recommended direction for fix
The correct fix is to simplify the pipeline to one consistent strategy:

- choose one page size and stick to it
- avoid scaling the painter by a factor above 1.0 unless absolutely required
- reduce the effective document width using a hard margin in points/pixels
- keep the left edge anchored at zero and reduce only the total width
- use one consistent thermal-print backend path instead of mixing multiple implementations

## Temporary conclusion
This regression is not caused by the receipt data itself; it is caused by the print geometry stack being inconsistent and over-scaled. The printer output path is effectively drawing a wider document than the physical 80mm paper can accommodate.

This report is for documentation only and does not modify the working code.
