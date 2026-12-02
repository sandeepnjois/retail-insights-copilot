import { isDark } from './settings'
import { useEffect, useState } from 'react'

/** Chart theme shared by answer charts and the admin dashboard (validated dataviz palette, light + dark). */
const PALETTE = {
  light: { series: ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17'],
           surface: '#ffffff', ink: '#1d1d1b', ink2: '#55534e', muted: '#8a877f', grid: '#ecebe7', axis: '#6f6c65' },
  dark: { series: ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23'],
          surface: '#1e1f1c', ink: '#ecebe6', ink2: '#c3c1b9', muted: '#8d8b84', grid: '#2b2c28', axis: '#9a978f' },
}

export const CHART_FONT = 'Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif'
/** Axis label size; chartLayout measures labels at this size. */
export const axisLabelSize = (large = false) => 11.5 * (large ? 1.15 : 1)

export function theme(dark: boolean, large = false) {
  const c = dark ? PALETTE.dark : PALETTE.light
  const font = CHART_FONT
  const fs = large ? 1.15 : 1
  return {
    background: 'transparent',
    font,
    padding: { left: 6, right: 12, top: 8, bottom: 6 },
    view: { stroke: null },
    range: { category: c.series },
    mark: { tooltip: true, color: c.series[0] },     // hover layer by default; single series = slot 1
    axis: { labelColor: c.axis, titleColor: c.ink2, labelFontSize: axisLabelSize(large), titleFontSize: 12 * fs, titleFontWeight: 500,
            gridColor: c.grid, gridWidth: 1, domainColor: c.grid, tickColor: c.grid,
            labelPadding: 8, titlePadding: 14 },          // breathing room between ticks, labels and titles
    // Continuous x axes thin overlapping ticks; category axes are laid out per chart by chartLayout.ts.
    axisX: { grid: false, labelAngle: 0, labelOverlap: 'greedy', labelLimit: 140, labelSeparation: 10 },
    axisY: { domain: false, ticks: false, labelLimit: 200 },
    legend: { labelColor: c.ink2, titleColor: c.ink2, labelFontSize: 12 * fs, titleFontSize: 12 * fs, orient: 'top',
              symbolStrokeWidth: 2, padding: 6, rowPadding: 6 },
    title: { color: c.ink, fontSize: 13.5, fontWeight: 600, anchor: 'start', subtitleColor: c.muted, offset: 10 },
    header: { labelColor: c.ink2, titleColor: c.ink2 },
    line: { strokeWidth: 2, strokeCap: 'round', strokeJoin: 'round' },
    point: { size: 64, filled: true, stroke: c.surface, strokeWidth: 2 },
    bar: { cornerRadiusEnd: 4 },
    rule: { color: c.ink2, strokeWidth: 1.25, opacity: 0.8 },
    text: { color: c.ink2, fontSize: 11 * fs },
    scale: { bandPaddingInner: 0.35 },
  }
}

/** Dark colours on? Follows Settings > Appearance > Theme, and the system when that is "system". */
export function useDarkMode() {
  const q = '(prefers-color-scheme: dark)'
  const [dark, setDark] = useState(isDark)
  useEffect(() => {
    const m = window.matchMedia(q)
    const on = () => setDark(isDark())
    m.addEventListener('change', on)
    window.addEventListener('ric:theme', on)
    return () => { m.removeEventListener('change', on); window.removeEventListener('ric:theme', on) }
  }, [])
  return dark
}
