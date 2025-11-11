"use client"

import { useEffect, useMemo, useRef, useState } from "react"

type Point = { t: number; v: number }

interface PortfolioChartProps {
  wsUrl?: string
  height?: number
  maxPoints?: number
}

export default function PortfolioChart({
  wsUrl,
  height = 220,
  maxPoints = 300,
}: PortfolioChartProps) {
  const [points, setPoints] = useState<Point[]>([])
  const [connected, setConnected] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const wsRef = useRef<WebSocket | null>(null)

  const resolvedWsUrl = useMemo(() => {
    const base = typeof process !== "undefined" ? process.env.NEXT_PUBLIC_WS_BASE : undefined
    const root = wsUrl || `${base || "ws://localhost:8000"}/ws/portfolio`
    return root
  }, [wsUrl])

  useEffect(() => {
    let isMounted = true
    let retryTimeout: ReturnType<typeof setTimeout> | null = null

    const connect = () => {
      try {
        const ws = new WebSocket(resolvedWsUrl)
        wsRef.current = ws
        ws.onopen = () => {
          if (!isMounted) return
          setConnected(true)
          setError(null)
        }
        ws.onmessage = (evt) => {
          try {
            const data = JSON.parse(evt.data)
            if (typeof data?.portfolio_value === "number" && typeof data?.t === "number") {
              const tMs = data.t < 2_000_000_000 ? data.t * 1000 : data.t
              const point: Point = { t: tMs, v: data.portfolio_value }
              if (!isMounted) return
              setPoints((prev) => {
                const next = [...prev, point]
                if (next.length > maxPoints) next.shift()
                return next
              })
            }
          } catch (_) {
            // ignore malformed messages
          }
        }
        ws.onerror = () => {
          if (!isMounted) return
          setError("WebSocket error")
        }
        ws.onclose = () => {
          if (!isMounted) return
          setConnected(false)
          // retry with backoff
          retryTimeout = setTimeout(connect, 2000)
        }
      } catch (e: any) {
        setError(e?.message || "Failed to connect")
        retryTimeout = setTimeout(connect, 2000)
      }
    }

    connect()

    return () => {
      isMounted = false
      if (retryTimeout) clearTimeout(retryTimeout)
      try {
        wsRef.current?.close()
      } catch {}
    }
  }, [resolvedWsUrl, maxPoints])

  // Chart dimensions
  const width = 800 // logical width for viewBox; will scale to container width
  const padding = { top: 8, right: 12, bottom: 20, left: 40 }
  const innerW = width - padding.left - padding.right
  const innerH = height - padding.top - padding.bottom

  const { path, minV, maxV, minT, maxT } = useMemo(() => {
    if (points.length === 0) {
      return { path: "", minV: 0, maxV: 1, minT: 0, maxT: 1 }
    }
    const minV = Math.min(...points.map((p) => p.v))
    const maxV = Math.max(...points.map((p) => p.v))
    const minT = Math.min(...points.map((p) => p.t))
    const maxT = Math.max(...points.map((p) => p.t))
    const vPad = (maxV - minV) * 0.1 || (maxV || 1) * 0.05
    const v0 = minV - vPad
    const v1 = maxV + vPad
    const tSpan = Math.max(1, maxT - minT)

    const toX = (t: number) => padding.left + ((t - minT) / tSpan) * innerW
    const toY = (v: number) => padding.top + innerH - ((v - v0) / Math.max(1e-9, v1 - v0)) * innerH

    const d = points
      .map((p, i) => `${i === 0 ? "M" : "L"}${toX(p.t)},${toY(p.v)}`)
      .join(" ")
    return { path: d, minV: v0, maxV: v1, minT, maxT }
  }, [points, innerW, innerH, padding.left, padding.top])

  const last = points[points.length - 1]
  const lastValue = last?.v ?? null
  const lastTime = last?.t ? new Date(last.t) : null

  const fmtUSD = (x: number) =>
    new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: "USD",
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(x)

  const fmtTime = (t: number) => new Date(t).toLocaleTimeString()

  return (
    <div className="w-full">
      <div className="flex items-center justify-between mb-2">
        <div className="text-yellow-400 text-sm">
          {connected ? "Live" : "Disconnected"}
          {error ? ` · ${error}` : ""}
        </div>
        <div className="text-yellow-400 text-sm">
          {lastValue != null ? fmtUSD(lastValue) : "—"}
          {lastTime ? ` · ${lastTime.toLocaleTimeString()}` : ""}
        </div>
      </div>
      <svg
        role="img"
        aria-label="Portfolio value over time"
        viewBox={`0 0 ${width} ${height}`}
        className="w-full"
      >
        <rect x={0} y={0} width={width} height={height} fill="transparent" />

        {/* Y axis labels (min/mid/max) */}
        <g>
          <text x={4} y={padding.top + 10} fill="#facc15" fontSize="10">
            {fmtUSD(maxV)}
          </text>
          <text x={4} y={padding.top + innerH / 2} fill="#facc15" fontSize="10">
            {fmtUSD((minV + maxV) / 2)}
          </text>
          <text x={4} y={padding.top + innerH} fill="#facc15" fontSize="10">
            {fmtUSD(minV)}
          </text>
        </g>

        {/* X axis labels (start/end) */}
        {points.length > 1 && (
          <g>
            <text x={padding.left} y={height - 4} fill="#facc15" fontSize="10">
              {fmtTime(minT)}
            </text>
            <text x={width - padding.right - 60} y={height - 4} fill="#facc15" fontSize="10">
              {fmtTime(maxT)}
            </text>
          </g>
        )}

        {/* Line path */}
        <path d={path} fill="none" stroke="#facc15" strokeWidth={2} />

        {/* Area under curve for subtle fill */}
        {points.length > 1 && (
          <path
            d={`${path} L ${width - padding.right},${height - padding.bottom} L ${padding.left},${height - padding.bottom} Z`}
            fill="url(#grad)"
            opacity={0.1}
          />
        )}

        <defs>\n+          <linearGradient id="grad" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor="#facc15" stopOpacity="0.7" />
            <stop offset="100%" stopColor="#facc15" stopOpacity="0" />
          </linearGradient>
        </defs>
      </svg>
    </div>
  )
}


