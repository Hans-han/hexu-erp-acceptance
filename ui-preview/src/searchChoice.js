function normalizeCompact(value) {
  if (value == null) return '';
  return String(value).normalize('NFKC').trim().toLowerCase().replace(/[\s，,]/g, '');
}

function normalizeExact(value) {
  if (value == null) return '';
  return String(value).normalize('NFKC').trim().toLowerCase();
}

const isQueryAction = opt => opt.r?.page === 'trade' && opt.r.q != null;
const isAdRestricted = opt => opt.r?.page === 'ads' || opt.r?.view === 'orders' || opt.r?.pick != null;

function hasExactStockMatch(stockRows, exactTerm) {
  if (!exactTerm || !Array.isArray(stockRows) || stockRows.length === 0) return false;
  for (const row of stockRows) {
    if (!row || typeof row !== 'object') continue;
    const goodsNo = normalizeExact(row.goodsNo);
    const skuBarcode = normalizeExact(row.skuBarcode);
    if ((goodsNo && goodsNo === exactTerm) || (skuBarcode && skuBarcode === exactTerm)) {
      return true;
    }
  }
  return false;
}

export function searchChoice(options, term, stockRows, adAccess) {
  if (!Array.isArray(options) || options.length === 0) return -1;

  const exactTerm = normalizeExact(term);
  const compactTerm = normalizeCompact(term);
  const canUseAds = Boolean(adAccess);

  const isEligible = (opt) =>
    Boolean(opt && typeof opt === 'object' && (canUseAds || !isAdRestricted(opt)));

  if (compactTerm && canUseAds) {
    const exactAdIdx = options.findIndex(
      (opt) => isEligible(opt) && opt.group === '投放账户' && opt.r?.account === compactTerm
    );
    if (exactAdIdx !== -1) return exactAdIdx;
  }


  if (exactTerm && hasExactStockMatch(stockRows, exactTerm)) {
    const stockIdx = options.findIndex((opt) => isEligible(opt) && isQueryAction(opt) && opt.r.view === 'stock');
    if (stockIdx !== -1) return stockIdx;
  }

  // Do not silently route an unknown pasted account number to another business.
  if (/^\d{12,}$/.test(compactTerm)) return -1;
  return options.findIndex(opt => isEligible(opt) && !isQueryAction(opt));
}
