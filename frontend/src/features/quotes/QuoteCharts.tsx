import { useEffect, useRef } from 'react'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { PALETTE as P } from '../../lib/palette'

echarts.use([BarChart, LineChart, GridComponent, TooltipComponent, LegendComponent, MarkLineComponent, CanvasRenderer])

const BROKER_COLORS = [P.ink, P.series[1], P.series[2], P.accent, '#8a7d76']
const axis = { axisLine: { lineStyle: { color: P.line } }, axisTick: { show: false }, axisLabel: { color: P.muted, fontSize: 11 } }
const tooltip = { backgroundColor: P.surface, borderColor: P.line, borderRadius: 12, padding: [10, 14], textStyle: { color: P.ink, fontSize: 12 } }

function useChart(option: echarts.EChartsCoreOption, deps: unknown[]) {
  const ref = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts>()
  useEffect(() => {
    if (!ref.current) return
    chart.current = echarts.init(ref.current)
    const ro = new ResizeObserver(() => chart.current?.resize())
    ro.observe(ref.current)
    return () => { ro.disconnect(); chart.current?.dispose() }
  }, [])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { chart.current?.setOption(option, true) }, deps)
  return ref
}

/** 报价折合的波动率 ÷ 实际波动：每 0.1 一档有多少只票。两条竖线是“偏便宜”“偏贵”的门槛。 */
export function RatioHist({ hist, cheap, rich }: { hist: { lo: number; n: number }[]; cheap?: number; rich?: number }) {
  const ref = useChart({
    animation: false, textStyle: { fontFamily: P.sans },
    grid: { left: 40, right: 12, top: 16, bottom: 28 },
    tooltip: { ...tooltip, trigger: 'axis', formatter: (ps: { dataIndex: number }[]) => {
      const h = hist[ps[0].dataIndex]
      return `${h.lo.toFixed(1)} – ${(h.lo + 0.1).toFixed(1)} 倍<br/><b>${h.n}</b> 只`
    } },
    xAxis: { type: 'category', data: hist.map(h => h.lo.toFixed(1)), ...axis },
    yAxis: { type: 'value', ...axis, splitLine: { lineStyle: { color: P.line } } },
    series: [{
      type: 'bar', barCategoryGap: '12%',
      data: hist.map(h => ({ value: h.n, itemStyle: { color: cheap != null && h.lo + 0.05 <= cheap ? P.series[1] : rich != null && h.lo + 0.05 >= rich ? P.series[2] : P.faint, borderRadius: [3, 3, 0, 0] } })),
    }],
  }, [hist, cheap, rich])
  return <div ref={ref} className="qt-chart" />
}

/** 各家券商个股平值期权费的中位数，按天连起来：看整体是贵了还是便宜了。 */
export function LevelTrend({ level, tenor }: { level: { date: string; broker: string; m1: number | null; m3: number | null }[]; tenor: 'm1' | 'm3' }) {
  const dates = [...new Set(level.map(l => l.date))].sort()
  const brokers = [...new Set(level.map(l => l.broker))]
  const ref = useChart({
    animation: false, textStyle: { fontFamily: P.sans },
    legend: { type: 'scroll', top: 0, left: 0, right: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 4, textStyle: { color: P.ink2, fontSize: 12 },
              pageIconSize: 10, pageTextStyle: { color: P.muted, fontSize: 11 } },
    grid: { left: 48, right: 16, top: 40, bottom: 28 },
    tooltip: { ...tooltip, trigger: 'axis', valueFormatter: (v: number) => (v == null ? '—' : `${(v * 100).toFixed(2)}%`) },
    xAxis: { type: 'category', data: dates, boundaryGap: dates.length < 3, ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: string) => v.slice(5) } },
    yAxis: { type: 'value', scale: true, ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: number) => `${(v * 100).toFixed(1)}%` }, splitLine: { lineStyle: { color: P.line } } },
    series: brokers.map((b, k) => ({
      name: b, type: 'line', connectNulls: true, symbolSize: 6, showSymbol: dates.length < 20,
      lineStyle: { width: 2, color: BROKER_COLORS[k % BROKER_COLORS.length] }, itemStyle: { color: BROKER_COLORS[k % BROKER_COLORS.length] },
      data: dates.map(d => level.find(l => l.date === d && l.broker === b)?.[tenor] ?? null),
    })),
  }, [level, tenor])
  return <div ref={ref} className="qt-chart" />
}

/** 一只票的平值期权费历史：每家券商、每个期限一条线。 */
export function FeeHistory({ history, tenors }: { history: { date: string; broker: string; tenor: number; fee: number }[]; tenors: number[] }) {
  const dates = [...new Set(history.map(h => h.date))].sort()
  const keys = [...new Set(history.filter(h => tenors.includes(h.tenor)).map(h => `${h.broker} · ${h.tenor} 个月`))]
  const brokers = [...new Set(history.map(h => h.broker))]
  const ref = useChart({
    animation: false, textStyle: { fontFamily: P.sans },
    legend: { type: 'scroll', top: 0, left: 0, right: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 4, textStyle: { color: P.ink2, fontSize: 12 },
              pageIconSize: 10, pageTextStyle: { color: P.muted, fontSize: 11 } },
    grid: { left: 48, right: 16, top: 40, bottom: 28 },
    tooltip: { ...tooltip, trigger: 'axis', valueFormatter: (v: number) => (v == null ? '—' : `${(v * 100).toFixed(2)}%`) },
    xAxis: { type: 'category', data: dates, boundaryGap: dates.length < 3, ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: string) => v.slice(5) } },
    yAxis: { type: 'value', scale: true, ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: number) => `${(v * 100).toFixed(1)}%` }, splitLine: { lineStyle: { color: P.line } } },
    series: keys.map(k => {
      const [broker, t] = k.split(' · ')
      const tenor = parseInt(t, 10)
      const color = BROKER_COLORS[brokers.indexOf(broker) % BROKER_COLORS.length]
      return {
        name: k, type: 'line', connectNulls: true, symbolSize: 6, showSymbol: dates.length < 20,
        lineStyle: { width: 2, color, type: tenor === Math.min(...tenors) ? 'solid' : 'dashed' }, itemStyle: { color },
        data: dates.map(d => history.find(h => h.date === d && h.broker === broker && h.tenor === tenor)?.fee ?? null),
      }
    }),
  }, [history, tenors.join(',')])
  return <div ref={ref} className="qt-chart" />
}
