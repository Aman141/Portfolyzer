// Squarified treemap layout (Bruls, Huizing & van Wijk, 2000). Pure geometry: values only
// size rectangles; every number shown to the user comes from the backend.
//
// items: [{ value: number > 0, ... }] in any order. rect: { x, y, w, h }.
// Returns the items (largest first) with x, y, w, h added; areas are proportional to value.
export function squarify(items, rect) {
  const positive = items.filter((i) => i.value > 0).sort((a, b) => b.value - a.value)
  const total = positive.reduce((s, i) => s + i.value, 0)
  if (!total || rect.w <= 0 || rect.h <= 0) return []
  const scale = (rect.w * rect.h) / total
  const queue = positive.map((item) => ({ item, area: item.value * scale }))
  const out = []
  let { x, y, w, h } = rect
  let row = []

  const worst = (areas, side) => {
    const sum = areas.reduce((s, a) => s + a, 0)
    const max = Math.max(...areas)
    const min = Math.min(...areas)
    return Math.max((side * side * max) / (sum * sum), (sum * sum) / (side * side * min))
  }

  const layoutRow = () => {
    const sum = row.reduce((s, r) => s + r.area, 0)
    if (w >= h) {
      // column along the left edge
      const colW = sum / h
      let cy = y
      for (const r of row) {
        const rh = r.area / colW
        out.push({ ...r.item, x, y: cy, w: colW, h: rh })
        cy += rh
      }
      x += colW
      w -= colW
    } else {
      // row along the top edge
      const rowH = sum / w
      let cx = x
      for (const r of row) {
        const rw = r.area / rowH
        out.push({ ...r.item, x: cx, y, w: rw, h: rowH })
        cx += rw
      }
      y += rowH
      h -= rowH
    }
    row = []
  }

  while (queue.length) {
    const side = Math.min(w, h)
    const next = queue[0]
    const areas = row.map((r) => r.area)
    if (row.length === 0 || worst([...areas, next.area], side) <= worst(areas, side)) {
      row.push(queue.shift())
    } else {
      layoutRow()
    }
  }
  if (row.length) layoutRow()
  return out
}

// Layout sizes: each tile's EUR value, raised to a floor so that every holding gets a visible, labelled tile.
// minShare = the smallest share of the map a tile may take; capped so floored tiles never take over half of it.
// Only sizes change; every number shown still comes from the backend.
// groups: [{ tiles: [{ eur_value }] }]. Returns them with `value` set on each group and tile.
export function layoutValues(groups, minShare) {
  const values = groups.map((g) => g.tiles.map((t) => Math.max(Number(t.eur_value), 0)))
  const count = values.flat().filter((v) => v > 0).length
  const share = count ? Math.min(minShare, 0.5 / count) : 0
  let floored = values
  for (let pass = 0; pass < 3; pass++) {
    // the floor is a share of the floored total, which grows as tiles are raised: settle it in a few passes
    const total = floored.flat().reduce((s, v) => s + v, 0)
    floored = values.map((vs) => vs.map((v) => (v > 0 ? Math.max(v, share * total) : 0)))
  }
  return groups.map((g, i) => {
    const tiles = g.tiles.map((t, j) => ({ ...t, value: floored[i][j] }))
    return { ...g, tiles, value: tiles.reduce((s, t) => s + t.value, 0) }
  })
}
