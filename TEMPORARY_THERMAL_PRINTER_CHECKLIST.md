# Temporary 80mm Thermal Printer Checklist

Use this checklist only if the receipt is still narrower after updating the application. The file can be deleted after the printer is confirmed.

## Windows driver settings

1. Open **Settings > Bluetooth & devices > Printers & scanners**.
2. Select the configured thermal printer (currently `A6S`) and open **Printing preferences**.
3. Set the paper/receipt width to **80mm** (often shown as **79mm**, **80 x 100mm**, or a custom receipt size depending on the driver).
4. Set the layout to **Portrait** and disable options named **Fit to page**, **Shrink**, **Scale**, **Scale to fit**, or **Reduce/enlarge**. Use **100% / Actual size** if the driver provides a scale option.
5. Set left and right margins to the smallest supported values. Do not select a 58mm, label, or 40mm preset.
6. Apply the settings and print the printer's Windows test page. The test page should use the full printable width.

## Application checks

- Confirm **System Settings > Printing & Hardware > Paper Size** is `80mm`.
- Confirm the selected thermal printer name exactly matches the Windows printer name.
- Print one receipt with a single short item and one with a long item. The item table and totals should have similar left/right edges.
- If the Windows test page is also narrow, the issue is in the driver or printer hardware rather than the application. Reinstall or update the manufacturer's 80mm Windows driver and repeat the test.
- If the Windows test page is full width but the receipt is narrow, capture the printer model, driver name/version, and a screenshot of **Printing preferences** before changing further code.

## Hardware note

Some 80mm rolls have a usable print area of approximately 72–76mm because of the printer head's physical margins. That is normal; the receipt should not be compressed into approximately 33mm.
