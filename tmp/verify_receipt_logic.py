from views.a5_invoice_printer import _receipt_item_price_and_discount

stationery = {
    'name': 'Notebook',
    'category': 'Stationery',
    'price': 120.0,
    'quantity': 2,
    'discount_percent': 12.5,
    'wholesale_price': 90.0,
    'total': 240.0,
}
books = {
    'name': 'Novel',
    'category': 'Books',
    'price': 120.0,
    'quantity': 2,
    'discount_percent': 12.5,
    'wholesale_price': 90.0,
    'total': 240.0,
}

s = _receipt_item_price_and_discount(stationery)
b = _receipt_item_price_and_discount(books)

assert s['price'] == 90.0, s
assert s['discount_percent'] == 0.0, s
assert s['disc_amount'] == 0.0, s
assert s['total'] == 180.0, s

assert b['price'] == 120.0, b
assert b['discount_percent'] == 12.5, b
assert b['total'] == 240.0, b

print('receipt category assertions passed')
