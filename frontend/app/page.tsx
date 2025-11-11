"use client"

import { useState, useEffect } from "react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { RefreshCw, TrendingUp, Wallet, Activity, Play, Square } from "lucide-react"
import PortfolioChart from "@/components/portfolio-chart"

// Mock balance data structure based on the API
interface BalanceData {
  balances: Array<{
    asset: string
    free: string
    locked: string
  }>
  totalUSD: number
}

export default function CryptoDashboard() {
  const [balance, setBalance] = useState<BalanceData | null>(null)
  const [loading, setLoading] = useState(true)
  const [lastUpdated, setLastUpdated] = useState<Date>(new Date())
  const [botStatus, setBotStatus] = useState<'running' | 'stopped'>('stopped')
  const [botLoading, setBotLoading] = useState(false)

  // Mock get_balance function that simulates the Python API
  const getBalance = async (): Promise<BalanceData> => {
    // Simulate API delay
    const res = await fetch("http://localhost:8000/balance")
    const data: Record<string, number> = await res.json()

    // Mock response data
    // Extract assets from data object
    const balances = Object.entries(data).map(([asset, value]) => ({
      asset,
      free: (value as number).toString(),
      locked: "0.00"
    }));

    // Calculate totalUSD as sum of all asset values (assuming all are USD for now)
    const totalUSD = Object.values(data).reduce((sum, val) => sum + (val as number), 0);

    return {
      balances,
      totalUSD
    }
  }

  const fetchBalance = async () => {
    setLoading(true)
    try {
      const data = await getBalance()
      setBalance(data)
      setLastUpdated(new Date())
    } catch (error) {
      console.error("Failed to fetch balance:", error)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    // Fetch once on mount
    fetchBalance();
    checkBotStatus();
    // Set up polling every 10 seconds to update only balance
    const interval = setInterval(async () => {
      try {
        const data = await getBalance();
        setBalance(data);
        setLastUpdated(new Date());
      } catch (error) {
        // Optionally log error
      }
    }, 1000);
    // Clean up interval on unmount
    return () => clearInterval(interval);
  }, []);

  const formatCurrency = (amount: number) => {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: "USD",
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(amount)
  }

  const formatCrypto = (amount: string, decimals = 6) => {
    return Number.parseFloat(amount).toFixed(decimals)
  }

  // Bot control functions
  const checkBotStatus = async () => {
    try {
      const response = await fetch("http://localhost:8000/bot-status")
      const data = await response.json()
      setBotStatus(data.status)
    } catch (error) {
      console.error("Failed to check bot status:", error)
    }
  }

  const startBot = async () => {
    setBotLoading(true)
    try {
      const response = await fetch("http://localhost:8000/start-bot", {
        method: "POST",
      })
      const data = await response.json()
      if (data.status === "success") {
        setBotStatus('running')
        console.log("Bot started successfully")
      } else {
        console.error("Failed to start bot:", data.message)
      }
    } catch (error) {
      console.error("Failed to start bot:", error)
    } finally {
      setBotLoading(false)
    }
  }

  const stopBot = async () => {
    setBotLoading(true)
    try {
      const response = await fetch("http://localhost:8000/stop-bot", {
        method: "POST",
      })
      const data = await response.json()
      if (data.status === "success") {
        setBotStatus('stopped')
        console.log("Bot stopped successfully")
      } else {
        console.error("Failed to stop bot:", data.message)
      }
    } catch (error) {
      console.error("Failed to stop bot:", error)
    } finally {
      setBotLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-black text-yellow-400">
      {/* Header */}
      <header className="border-b border-yellow-400/20 bg-black/50 backdrop-blur-sm">
        <div className="container mx-auto px-4 py-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <Activity className="h-8 w-8 text-yellow-400" />
              <h1 className="text-2xl font-bold text-yellow-400">CryptoAI Trading</h1>
            </div>
            <div className="flex items-center gap-2">
              <Button
                onClick={startBot}
                disabled={botLoading || botStatus === 'running'}
                variant="outline"
                className="border-green-400/30 text-green-400 hover:bg-green-400/10 hover:text-green-300 bg-transparent"
              >
                <Play className="h-4 w-4 mr-2" />
                Run Bot
              </Button>
              <Button
                onClick={stopBot}
                disabled={botLoading || botStatus === 'stopped'}
                variant="outline"
                className="border-red-400/30 text-red-400 hover:bg-red-400/10 hover:text-red-300 bg-transparent"
              >
                <Square className="h-4 w-4 mr-2" />
                Stop Bot
              </Button>
              <Button
                onClick={fetchBalance}
                disabled={loading}
                variant="outline"
                className="border-yellow-400/30 text-yellow-400 hover:bg-yellow-400/10 hover:text-yellow-300 bg-transparent"
              >
                <RefreshCw className={`h-4 w-4 mr-2 ${loading ? "animate-spin" : ""}`} />
                Refresh
              </Button>
            </div>
          </div>
        </div>
      </header>

      {/* Main Dashboard */}
      <main className="container mx-auto px-4 py-8">
        {/* Bot Status */}
        <div className="mb-6">
          <Card className="bg-gray-900/50 border-yellow-400/20">
            <CardContent className="p-4">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Activity className="h-5 w-5 text-yellow-400" />
                  <span className="text-yellow-400 font-medium">Trading Bot Status</span>
                </div>
                <div className="flex items-center gap-2">
                  <div className={`w-3 h-3 rounded-full ${botStatus === 'running' ? 'bg-green-400 animate-pulse' : 'bg-red-400'}`}></div>
                  <span className={`text-sm font-medium ${botStatus === 'running' ? 'text-green-400' : 'text-red-400'}`}>
                    {botStatus === 'running' ? 'Running' : 'Stopped'}
                  </span>
                </div>
              </div>
            </CardContent>
          </Card>
        </div>

        {/* Portfolio Overview */}
        <div className="mb-8">
          <div className="flex items-center gap-2 mb-4">
            <Wallet className="h-6 w-6 text-yellow-400" />
            <h2 className="text-xl font-semibold text-yellow-400">Portfolio Balance</h2>
          </div>

          {loading ? (
            <Card className="bg-gray-900/50 border-yellow-400/20">
              <CardContent className="p-8">
                <div className="flex items-center justify-center">
                  <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-yellow-400"></div>
                </div>
                <p className="text-center text-yellow-400/70 mt-4">Loading portfolio balance...</p>
              </CardContent>
            </Card>
          ) : (
            <Card className="bg-gray-900/50 border-yellow-400/20 hover:border-yellow-400/40 transition-colors">
              <CardHeader className="pb-3">
                <CardTitle className="flex items-center justify-between text-yellow-400">
                  <span>Total Portfolio Value</span>
                  <TrendingUp className="h-5 w-5" />
                </CardTitle>
              </CardHeader>
              <CardContent>
                <div className="text-4xl font-bold text-yellow-400 mb-2">
                  {balance ? formatCurrency(balance.totalUSD) : "$0.00"}
                </div>
                <p className="text-yellow-400/70 text-sm">Last updated: {lastUpdated.toLocaleTimeString()}</p>

                {/* Live chart */}
                <div className="mt-4">
                  <PortfolioChart />
                </div>
              </CardContent>
            </Card>
          )}
        </div>

        {/* Asset Breakdown */}
        {balance && !loading && (
          <div>
            <h3 className="text-lg font-semibold text-yellow-400 mb-4">Asset Breakdown</h3>
            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
              {balance.balances
                .filter((asset) => Number.parseFloat(asset.free) > 0 || Number.parseFloat(asset.locked) > 0)
                .map((asset) => (
                  <Card
                    key={asset.asset}
                    className="bg-gray-900/30 border-yellow-400/20 hover:border-yellow-400/40 transition-colors"
                  >
                    <CardHeader className="pb-2">
                      <CardTitle className="text-yellow-400 text-lg">{asset.asset}</CardTitle>
                    </CardHeader>
                    <CardContent>
                      <div className="space-y-2">
                        <div className="flex justify-between">
                          <span className="text-yellow-400/70">Available:</span>
                          <span className="text-yellow-400 font-mono">{formatCrypto(asset.free)}</span>
                        </div>
                        {Number.parseFloat(asset.locked) > 0 && (
                          <div className="flex justify-between">
                            <span className="text-yellow-400/70">Locked:</span>
                            <span className="text-yellow-400 font-mono">{formatCrypto(asset.locked)}</span>
                          </div>
                        )}
                        <div className="flex justify-between border-t border-yellow-400/20 pt-2">
                          <span className="text-yellow-400/70">Total:</span>
                          <span className="text-yellow-400 font-mono font-semibold">
                            {formatCrypto((Number.parseFloat(asset.free) + Number.parseFloat(asset.locked)).toString())}
                          </span>
                        </div>
                      </div>
                    </CardContent>
                  </Card>
                ))}
            </div>
          </div>
        )}
      </main>
    </div>
  )
}
