"""Convert LCSC International product records without importing the store client."""
from lcsc3d.services.store_common import (StoreError, PART, decimal_number, public_url,
                                           quantity, text)

HOME = 'https://www.lcsc.com'


def international_product(raw):
    if not isinstance(raw, dict) or not PART.fullmatch(str(raw.get('productCode', ''))):
        raise StoreError('The international catalog returned an invalid product.')
    part = raw['productCode']
    images = raw.get('productImages') or [raw.get('productImageUrlBig') or raw.get('productImageUrl')]
    images = list(dict.fromkeys(public_url(value) for value in images if isinstance(value, str) and public_url(value)))
    thumbnail = public_url(raw.get('productImageUrl')) or (images[0] if images else '')
    params = [(text(p.get('paramNameEn'), 160), text(p.get('paramValueEn'), 16384))
              for p in (raw.get('paramVOList') or []) if isinstance(p, dict) and p.get('paramNameEn')]
    tiers = []
    if raw.get('isShowForeignPrice') is not False:
        for row in (raw.get('productPriceList') or [])[:100]:
            if not isinstance(row, dict):
                continue
            start, price = quantity(row.get('ladder')), decimal_number(row.get('usdPrice'))
            if start and price is not None:
                tiers.append({'quantity': start, 'end': None, 'price': format(price, 'f')})
    return {'part': part, 'product_id': str(raw.get('productId') or ''),
            'title': text(raw.get('productModel')), 'manufacturer': text(raw.get('brandNameEn')),
            'package': text(raw.get('encapStandard')), 'category': text(raw.get('wmCatalogNameEn') or raw.get('catalogName')),
            'description': text(raw.get('productIntroEn') or raw.get('productNameEn'), 16384),
            'parameters': params, 'images': images, 'image': images[0] if images else '',
            'thumbnails': [thumbnail] if thumbnail else [],
            'datasheet': public_url(raw.get('pdfUrl')), 'store_url': HOME + '/product-detail/' + part + '.html',
            'stock': quantity(raw.get('stockNumber')), 'min_quantity': quantity(raw.get('minBuyNumber')) or 1,
            'unit': text(raw.get('productUnit')) or 'Piece', 'price_tiers': sorted(tiers, key=lambda p: p['quantity']),
            'currency': 'USD', 'currency_symbol': 'US$', 'detail_source': 'LCSC International', 'resources': {}}