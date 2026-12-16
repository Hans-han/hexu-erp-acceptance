// Both labels come from the verified catalog. A capacity in a name alone proves nothing.
export function countedByPiece(row) {
  return row?.unitName === 'ml' && row.displayUnit === '个'
    && typeof row.displaySpec === 'string' && !!row.displaySpec.trim()
}

export const stockUnit = row => countedByPiece(row) ? row.displayUnit : row.unitName
export const stockSpec = row => countedByPiece(row) ? row.displaySpec : row.skuName

// Avoid repeating the verified capacity next to the spec. Keep the original name
// on the inventory row for search, detail and order binding.
export function stockName(row) {
  if (!countedByPiece(row) || !row.goodsName) return row.goodsName
  const compact = s => s.replace(/\s/g, '').toLowerCase()
  return row.goodsName.replace(/\d+(?:\.\d+)?\s*ml\b/gi,
    text => compact(text) === compact(row.displaySpec) ? '' : text).trim()
}
