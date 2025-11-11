import time
import hmac
import hashlib
import requests
import logging
import math
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
import random
import yfinance as yf
try:
    import talib  # type: ignore
    HAS_TALIB = True
except Exception as _talib_exc:
    HAS_TALIB = False
import os
import csv
import json
from functools import wraps
import yfinance.exceptions
from decimal import Decimal, ROUND_DOWN
import threading
import config

# API Credentials
API_KEY = config.ROOSTOO_API_KEY
API_SECRET = config.ROOSTOO_API_SECRET

# Retry decorator for rate limiting
def retry_on_rate_limit(max_retries=3, initial_delay=30):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            retries = 0
            delay = initial_delay
            while retries < max_retries:
                try:
                    return func(*args, **kwargs)
                except yfinance.exceptions.YFRateLimitError as e:
                    logging.warning(f"Rate limit error in {func.__name__}: {e}. Retrying in {delay} seconds...")
                    time.sleep(delay)
                    retries += 1
                    delay *= 2  # Exponential backoff
            logging.error(f"Max retries ({max_retries}) reached for {func.__name__}. Skipping.")
            return None
        return wrapper
    return decorator

# Configure logging
logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s %(levelname)s: %(message)s')
if not HAS_TALIB:
    logging.warning("TA-Lib not available. Indicators will be disabled and the bot will HOLD.")

# --- CONFIGURATION ---
API_BASE_URL = "https://mock-api.roostoo.com"
RISK_FREE_RATE = 0.001
FETCH_INTERVAL = 20
TRADING_INTERVAL = 20
POSITION_SIZE_PCT = 0.05
MAX_PORTFOLIO_RISK = 0.5
BUYING_COMMISSION = 0.001
SELLING_COMMISSION = 0.001
STOP_LOSS_PCT = 0.03
TAKE_PROFIT_PCT = 0.06
MIN_SCORE_THRESHOLD = 0.1
MIN_PROFIT_SCORE = 10.0
YF_HISTORICAL_PERIOD = "max"
YF_INTERVAL = "1h"
DATA_DIR = "data"
MAX_PRICE_RECORDS = 10000
MAX_TRADE_RECORDS = 1000
MAX_OPEN_TRADES = 5
MAX_TRADE_VALUE_PCT = 0.06
BASE_RESISTANCE = 0.0
RESISTANCE_SCALING_FACTOR = 0.005

# Technical Indicator Parameters
RSI_PERIOD = 10
RSI_OVERBOUGHT = 70
RSI_OVERSOLD = 30
MACD_FAST = 8
MACD_SLOW = 21
MACD_SIGNAL = 9
BBANDS_PERIOD = 15
BBANDS_NBDEV = 2
STOCH_K = 10
STOCH_D = 3
STOCH_SLOWD = 3

# --- UTILITY FUNCTIONS ---
def ensure_data_directory():
    os.makedirs(DATA_DIR, exist_ok=True)

def append_trade_to_file(trade, trade_num):
    try:
        ensure_data_directory()
        filename = os.path.join(DATA_DIR, "trades.csv")
        file_exists = os.path.exists(filename)
        with open(filename, "a", newline='') as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(["TradeNo", "Timestamp", "Action", "Coin", "Pair", "Price", "Amount", 
                                "CashSpent", "Commission", "TotalCost", "CashBalance", "Profit", "OrderID", "APIResponse"])
            trade_data = [
                trade_num,
                trade["timestamp"].isoformat(),
                trade["action"],
                trade["coin"],
                trade["pair"],
                trade["price"],
                trade["amount"],
                trade.get("cash_spent", 0),
                trade.get("commission", 0),
                trade.get("total_cost", 0),
                trade.get("cash_balance", 0),
                trade.get("profit", 0),
                trade.get("order_id", "N/A"),
                trade.get("api_response", "N/A")
            ]
            writer.writerow(trade_data)
    except Exception as e:
        logging.error(f"Error appending trade to file: {e}")

def read_price_history(coin):
    try:
        filename = os.path.join(DATA_DIR, f"price_history_{coin}.csv")
        if os.path.exists(filename):
            df = pd.read_csv(filename)
            return df[["timestamp", "price"]].to_dict('records')
        return []
    except Exception as e:
        logging.error(f"Failed to read price history for {coin}: {e}")
        return []

def append_price_history(coin, timestamp, price):
    try:
        ensure_data_directory()
        filename = os.path.join(DATA_DIR, f"price_history_{coin}.csv")
        file_exists = os.path.exists(filename)
        with open(filename, "a", newline='') as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(["timestamp", "price"])
            writer.writerow([timestamp.isoformat(), price])
        
        df = pd.read_csv(filename)
        if len(df) > MAX_PRICE_RECORDS:
            df = df.tail(MAX_PRICE_RECORDS)
            df.to_csv(filename, index=False)
    except Exception as e:
        logging.error(f"Failed to append price history for {coin}: {e}")

def read_trade_history(coin):
    try:
        filename = os.path.join(DATA_DIR, f"trade_history_{coin}.json")
        if os.path.exists(filename):
            with open(filename, "r") as f:
                trades = json.load(f)
            return trades
        return []
    except Exception as e:
        logging.error(f"Failed to read trade history for {coin}: {e}")
        return []

def append_trade_history(coin, trade):
    try:
        ensure_data_directory()
        filename = os.path.join(DATA_DIR, f"trade_history_{coin}.json")
        trades = read_trade_history(coin)
        
        trade_copy = trade.copy()
        trade_copy["timestamp"] = trade_copy["timestamp"].isoformat()
        trades.append(trade_copy)
        
        if len(trades) > MAX_TRADE_RECORDS:
            trades = trades[-MAX_TRADE_RECORDS:]
        
        with open(filename, "w") as f:
            json.dump(trades, f, indent=2)
    except Exception as e:
        logging.error(f"Failed to append trade history for {coin}: {e}")

# --- API CLIENT ---
class RoostooAPIClient:
    def __init__(self, api_key, secret_key, base_url=API_BASE_URL):
        self.api_key = api_key
        self.secret_key = secret_key.encode()
        self.base_url = base_url
        self.api_call_count = 0
        self.successful_orders = 0
        self.failed_orders = 0
        self._last_api_call = 0
        self._rate_limit_lock = threading.Lock()
        logging.info("Roostoo API Client initialized for live trading.")
        logging.info("Ensure your API key has 'trade' and 'read' permissions.")

    def _rate_limit(self):
        min_interval = 0.23
        with self._rate_limit_lock:
            now = time.time()
            elapsed = now - getattr(self, '_last_api_call', 0)
            if elapsed < min_interval:
                time.sleep(min_interval - elapsed)
            self._last_api_call = time.time()

    def _get_timestamp(self):
        return int(time.time() * 1000)

    def _sign(self, params: dict):
        sorted_items = sorted(params.items())
        query_string = '&'.join([f"{key}={value}" for key, value in sorted_items])
        signature = hmac.new(self.secret_key, query_string.encode(), hashlib.sha256).hexdigest()
        return signature, query_string

    def _headers(self, params: dict, is_signed=False):
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "RoostooTradingBot/1.0"
        }
        if is_signed:
            signature, _ = self._sign(params)
            headers["RST-API-KEY"] = self.api_key
            headers["MSG-SIGNATURE"] = signature
        return headers

    def _handle_response(self, response):
        self.api_call_count += 1
        if response.status_code != 200:
            logging.error(f"HTTP Error: {response.status_code} {response.text}")
            return None
        try:
            data = response.json()
            logging.debug(f"API Response: {data}")
            return data
        except Exception as e:
            logging.error(f"JSON decode error: {e}, Response: {response.text}")
            return None

    def list_of_coins(self):
        self._rate_limit()
        response = requests.get(self.base_url + "/v3/exchangeInfo")
        try:
            return list(self._handle_response(response)["TradePairs"].keys())
        except Exception as e:
            logging.error(f"Error in list_of_coins: {e}")
            return ["BTC/USD", "ETH/USD"]

    def get_ticker(self, pair=None):
        self._rate_limit()
        try:
            url = f"{self.base_url}/v3/ticker"
            params = {"timestamp": self._get_timestamp()}
            if pair:
                params["pair"] = pair
            headers = self._headers(params, is_signed=False)
            response = requests.get(url, params=params, headers=headers)
            return self._handle_response(response)
        except Exception as e:
            logging.error(f"Error in get_ticker: {e}")
            return None

    def get_balance(self):
        self._rate_limit()
        try:
            params = {"timestamp": self._get_timestamp()}
            response = requests.get(
                f"{self.base_url}/v3/balance",
                params=params,
                headers=self._headers(params, is_signed=True))
            data = self._handle_response(response)
            return data if data else {"SpotWallet": {"USD": {"Free": 10000}}}
        except Exception as e:
            logging.error(f"Error in get_balance: {e}")
            return {"SpotWallet": {"USD": {"Free": 10000}}}

    def place_order(self, coin, side, qty, price=None):
        self._rate_limit()
        try:
            logging.info(f"🔄 ATTEMPTING {side} ORDER: {qty} {coin} at price {price if price else 'MARKET'}")
            params = {
                "timestamp": self._get_timestamp(),
                "pair": f"{coin}/USD",
                "side": side.upper(),
                "quantity": qty,
                "type": "MARKET" if not price else "LIMIT"
            }
            if price:
                params["price"] = str(price)
            self._rate_limit()
            if self.get_ticker()["Data"][coin+"/USD"]["LastPrice"]*qty < 2000:
                params["quantity"] = int(2000/self.get_ticker()["Data"][coin+"/USD"]["LastPrice"])
            logging.info(f"📤 API CALL PARAMS: {params}")
            response = requests.post(
                f"{self.base_url}/v3/place_order",
                data=params,
                headers=self._headers(params, is_signed=True)
            )
            logging.info(f"📥 RAW API RESPONSE: Status={response.status_code}, Body={response.text}")
            data = self._handle_response(response)
            print(data)
            if data.get("ErrMsg")=='minimal order is 1.000000 USD' or data.get("ErrMsg")=='quantity step size error':
                self._rate_limit()
                params["quantity"] = int(2000/self.get_ticker()["Data"][coin+"/USD"]["LastPrice"])
                response = requests.post(
                    f"{self.base_url}/v3/place_order",
                    data=params,
                    headers=self._headers(params, is_signed=True)
                )
                data = self._handle_response(response)
            if data and data.get("Success"):
                order_id = data.get("OrderId", "N/A")
                self.successful_orders += 1
                try:
                    filename = os.path.join(DATA_DIR, "api_calls.log")
                    with open(filename, "a") as file:
                        file.write(f"{datetime.now().isoformat()} - SUCCESS: {side} {qty} {coin} - Order ID: {order_id}\n")
                        file.write(f"  Response: {data}\n")
                except Exception as e:
                    logging.error(f"Failed to write to API log: {e}")
                logging.info(f"✅ ORDER PLACED SUCCESSFULLY: {side} {qty} {coin} - Order ID: {order_id}")
                return data
            else:
                self.failed_orders += 1
                error_msg = data.get("Message", "Unknown error") if data else "No response data"
                logging.error(f"❌ ORDER FAILED: {side} {qty} {coin} - Error: {error_msg}")
                try:
                    filename = os.path.join(DATA_DIR, "api_calls.log")
                    with open(filename, "a") as file:
                        file.write(f"{datetime.now().isoformat()} - FAILED: {side} {qty} {coin} - Error: {error_msg}\n")
                        file.write(f"  Response: {data}\n")
                except Exception as e:
                    logging.error(f"Failed to write to API log: {e}")
                return None
        except requests.exceptions.Timeout:
            logging.error(f"⏰ TIMEOUT: {side} order for {coin} timed out")
            return None
        except requests.exceptions.ConnectionError:
            logging.error(f"🔌 CONNECTION ERROR: Failed to connect to API for {side} order {coin}")
            return None
        except Exception as e:
            logging.error(f"💥 EXCEPTION in place_order: {e}")
            return None

    def cancel_order(self, pair):
        self._rate_limit()
        try:
            params = {"timestamp": self._get_timestamp(), "pair": pair}
            response = requests.post(
                f"{self.base_url}/v3/cancel_order",
                data=params,
                headers=self._headers(params, is_signed=True))
            return self._handle_response(response)
        except Exception as e:
            logging.error(f"Error in cancel_order: {e}")
            return None

    def get_api_stats(self):
        return {
            "total_calls": self.api_call_count,
            "successful_orders": self.successful_orders,
            "failed_orders": self.failed_orders,
            "success_rate": (self.successful_orders / max(1, self.successful_orders + self.failed_orders)) * 100
        }

# --- COIN SELECTION STRATEGY ---
class CoinSelector:
    def __init__(self, api_client, list_of_coins):
        self.api_client = api_client
        self.price_history = {}
        self.trade_history = {}
        self.historical_data = {}
        self.historical_data_timestamps = {}
        self.recent_scores = []
        self.last_fetch_time = 0
        self.ticker_mapping = {pair: pair.replace("/", "-") for pair in list_of_coins}
        self.cache_duration = 172800  # 48 hours
        self.max_tickers_per_cycle = 10
    
    def save_historical_data_to_csv(self, ticker, df):
        try:
            coin = ticker.split("-")[0]
            filename = os.path.join(DATA_DIR, f"price_history_{coin}.csv")
            df.to_csv(filename)
            logging.info(f"Saved historical data for {ticker} to {filename}")
        except Exception as e:
            logging.error(f"Error saving historical data for {ticker} to CSV: {e}")

    def fetch_all_historical_data(self):
        tickers = list(self.ticker_mapping.values())
        try:
            for ticker in tickers:
                asset = yf.Ticker(ticker)
                hist = asset.history(period=YF_HISTORICAL_PERIOD, interval=YF_INTERVAL)
                if hist.empty:
                    hist = asset.history(period="2y", interval=YF_INTERVAL)
                    if hist.empty:
                        hist = asset.history(period="1y", interval=YF_INTERVAL)
                        if hist.empty:
                            hist = asset.history(period="6mo", interval="1h")
                            if hist.empty:
                                hist = asset.history(period="1y", interval="1d")
                                if hist.empty:
                                    logging.warning(f"No historical data for {ticker}")
                                    self.historical_data[ticker] = None
                                    continue
                self.historical_data[ticker] = hist
                self.historical_data_timestamps[ticker] = time.time()
                logging.info(f"Fetched and cached historical data for {ticker}")
                time.sleep(random.uniform(0.5, 1.5))
        except Exception as e:
            logging.error(f"Error fetching historical data for all tickers: {e}")
            for ticker in tickers:
                self.historical_data[ticker] = None

    def update_trade_history(self, coin, trade):
        append_trade_history(coin, trade)

    @retry_on_rate_limit(max_retries=5, initial_delay=10)
    def fetch_historical_data(self, ticker):
        current_time = time.time()
        if ticker in self.historical_data and ticker in self.historical_data_timestamps:
            if current_time - self.historical_data_timestamps[ticker] < self.cache_duration:
                logging.debug(f"Using cached historical data for {ticker}")
                return self.historical_data[ticker]
        try:
            asset = yf.Ticker(ticker)
            hist = asset.history(period=YF_HISTORICAL_PERIOD, interval=YF_INTERVAL)
            if hist.empty:
                hist = asset.history(period="2y", interval=YF_INTERVAL)
                if hist.empty:
                    hist = asset.history(period="1y", interval=YF_INTERVAL)
                    if hist.empty:
                        hist = asset.history(period="6mo", interval="1h")
                        if hist.empty:
                            hist = asset.history(period="1y", interval="1d")
                            if hist.empty:
                                logging.warning(f"No historical data for {ticker}")
                                return None
            self.historical_data[ticker] = hist
            self.historical_data_timestamps[ticker] = current_time
            logging.info(f"Fetched and cached historical data for {ticker}")
            time.sleep(random.uniform(0.5, 1.5))
            return hist
        except Exception as e:
            logging.error(f"Error fetching historical data for {ticker}: {e}")
            return None

    def calculate_historical_metrics(self, hist, coin=None):
        if coin and self.price_history.get(coin) and len(self.price_history[coin]) >= 50:
            prices = np.array([float(record["price"]) for record in self.price_history[coin]])
            closes = pd.Series(prices)
            returns = closes.pct_change().dropna()
            annualized_return = ((1 + returns.mean()) ** 252 - 1) * 100
            volatility = returns.std() * np.sqrt(252) * 100
            ma50 = closes.rolling(window=50).mean().iloc[-1]
            ma200 = closes.rolling(window=min(200, len(closes))).mean().iloc[-1]
            ma_signal = 1 if ma50 > ma200 else 0
            logging.debug(f"Using local price history for {coin} metrics")
            return annualized_return, volatility, ma_signal
        if hist is None or len(hist) < 50:
            return 0, 0, 0
        closes = hist["Close"]
        returns = closes.pct_change().dropna()
        annualized_return = ((1 + returns.mean()) ** 252 - 1) * 100
        volatility = returns.std() * np.sqrt(252) * 100
        ma50 = closes.rolling(window=50).mean().iloc[-1]
        ma50 = float(ma50) if not np.isnan(ma50) else 0.0
        ma200 = closes.rolling(window=200).mean().iloc[-1]
        ma200 = float(ma200) if not np.isnan(ma200) else 0.0
        ma_signal = 1 if ma50 > ma200 else 0
        return annualized_return, volatility, ma_signal

    def calculate_coin_score(self, coin, pair):
        score = 0
        price_history = read_price_history(coin)
        if price_history and len(price_history) >= 10:
            prices = np.array([float(record["price"]) for record in price_history])
            short_term_volatility = np.std(prices) / np.mean(prices)
            score += short_term_volatility * 50
        else:
            score += 0.1
        trade_history = read_trade_history(coin)
        if trade_history:
            profits = [t["profit_pct"] for t in trade_history if "profit_pct" in t]
            avg_profit = np.mean(profits) if profits else 0
            win_rate = len([p for p in profits if p > 0]) / len(profits) if profits else 0.5
            score += avg_profit * 10 + win_rate * 20
        else:
            score += 0.2
        ticker = self.ticker_mapping.get(pair, None)
        if ticker and ticker in self.historical_data:
            hist = self.historical_data[ticker]
        else:
            hist = None
        annualized_return, long_term_volatility, ma_signal = self.calculate_historical_metrics(hist, coin)
        if hist is not None:
            score += annualized_return * 0.5
            score += long_term_volatility * 0.2
            score += ma_signal * 10
        else:
            if price_history and len(price_history) >= 50:
                prices = np.array([float(record["price"]) for record in price_history])
                closes = pd.Series(prices)
                returns = closes.pct_change().dropna()
                annualized_return = ((1 + returns.mean()) ** 252 - 1) * 100
                volatility = returns.std() * np.sqrt(252) * 100
                ma50 = closes.rolling(window=50).mean().iloc[-1]
                ma200 = closes.rolling(window=min(200, len(closes))).mean().iloc[-1]
                ma_signal = 1 if ma50 > ma200 else 0
                score += annualized_return * 0.5
                score += volatility * 0.2
                score += ma_signal * 10
            else:
                score += 0.1
        score = max(score, MIN_SCORE_THRESHOLD)
        self.recent_scores.append(score)
        if len(self.recent_scores) > 100:
            self.recent_scores.pop(0)
        return score
    
    def get_dynamic_score_threshold(self):
        if not self.recent_scores:
            return MIN_PROFIT_SCORE
        return np.percentile(self.recent_scores, 75)

    def select_coins(self, ticker_data):
        # Use the known list of pairs from initialization
        pairs = list(self.ticker_mapping.keys())
        
        if time.time() - self.last_fetch_time > self.cache_duration:
            self.fetch_all_historical_data()
            self.last_fetch_time = time.time()
        if not pairs:
            return [("BTC", "BTC/USD", 0.0)]
        if not ticker_data or not ticker_data.get("Success"):
            logging.error("Invalid ticker data provided to select_coins")
            return [("BTC", "BTC/USD", 0.0)]
        for pair in pairs:
            if pair in ticker_data["Data"]:
                price = float(ticker_data["Data"][pair]["LastPrice"])
                coin = pair.split("/")[0]
                timestamp = datetime.now()
                append_price_history(coin, timestamp, price)
            else:
                logging.warning(f"No ticker data for {pair}")
        coin_scores = []
        for pair in pairs:
            coin = pair.split("/")[0]
            score = self.calculate_coin_score(coin, pair)
            coin_scores.append((coin, pair, score))
            time.sleep(random.uniform(0.2, 0.8))
        min_profit_score = max(MIN_PROFIT_SCORE, self.get_dynamic_score_threshold())
        coin_scores.sort(key=lambda x: x[2], reverse=True)
        selected = [(c, p, s) for c, p, s in coin_scores if s >= min_profit_score]
        if not selected and coin_scores:
            selected = [coin_scores[0]]
        logging.info(f"Selected {len(selected)} coins: {[c for c, p, s in selected]}, "
                    f"Scores: {[s for c, p, s in selected]}")
        return selected

# --- TRADING STRATEGY ---
class AutonomousStrategy:
    def __init__(self, lookback_period=20):
        self.lookback_period = lookback_period
        self.strategies = {}
        self.price_data = {}
        self.strategy_performance = {}
        self.strategy_trade_count = {}
        self.available_strategies = [
            "mean_reversion",
            "macd_crossover",
            "rsi_strategy",
            "bollinger_bands",
            "combined"
        ]
    
    def calculate_risk_levels(self, coin, entry_price):
        prices = np.array(self.price_data.get(coin, []))
        if len(prices) < 10:
            return 0.03, 0.06
        returns = np.diff(prices) / prices[:-1]
        volatility = np.std(returns) if len(returns) > 0 else 0.03
        stop_loss_pct = min(max(1.5 * volatility, 0.01), 0.05)
        take_profit_pct = max(1.5 * stop_loss_pct, (BUYING_COMMISSION + SELLING_COMMISSION) + 0.001)
        return stop_loss_pct, take_profit_pct
    
    def set_risk_levels(self, coin, entry_price):
        state = self.get_strategy_state(coin)
        stop_loss_pct, take_profit_pct = self.calculate_risk_levels(coin, entry_price)
        state["buy_price"] = entry_price
        state["stop_loss_price"] = entry_price * (1 - stop_loss_pct)
        state["take_profit_price"] = entry_price * (1 + take_profit_pct)
        state["buy_timestamp"] = time.time()
        logging.info(f"{coin} - Set Stop Loss: {state['stop_loss_price']:.6f} ({stop_loss_pct*100:.2f}%), "
                     f"Take Profit: {state['take_profit_price']:.6f} ({take_profit_pct*100:.2f}%)")

    def update_trailing_stop(self, coin, price):
        state = self.get_strategy_state(coin)
        if state["position_status"] != "HOLDING":
            return
        if state["highest_price"] is None or price > state["highest_price"]:
            state["highest_price"] = price
            state["trailing_stop_price"] = price * (1 - state["trailing_pct"])
            logging.info(f"{coin} - Updated Trailing Stop to {state['trailing_stop_price']:.6f} at price {price:.6f}")

    def check_trailing_stop(self, coin, price):
        state = self.get_strategy_state(coin)
        if state["position_status"] != "HOLDING":
            return False
        if state["trailing_stop_price"] and price <= state["trailing_stop_price"]:
            logging.info(f"{coin} - Trailing Stop Triggered at {price:.6f}")
            return True
        return False

    def get_strategy_state(self, coin):
        if coin not in self.strategies:
            self.strategies[coin] = {
                "no": 0,
                "price_mean": 0,
                "position_status": "CASH",
                "buy_price": None,
                "stop_loss_price": None,
                "take_profit_price": None,
                "buy_timestamp": None,
                "active_strategy": random.choice(self.available_strategies),
                "highest_price": None,
                "trailing_stop_price": None,
                "trailing_pct": 0.03
            }
            if coin not in self.price_data:
                self.price_data[coin] = []
            if coin not in self.strategy_performance:
                self.strategy_performance[coin] = {strat: 0.1 for strat in self.available_strategies}
                self.strategy_trade_count[coin] = {strat: 1 for strat in self.available_strategies}
        return self.strategies[coin]

    def update_price_data(self, coin, price):
        self.price_data[coin].append(price)
        if len(self.price_data[coin]) > max(RSI_PERIOD, MACD_SLOW, BBANDS_PERIOD, STOCH_K) + 10:
            self.price_data[coin].pop(0)

    def calculate_indicators(self, coin):
        prices = np.array(self.price_data.get(coin, []))
        if len(prices) < max(RSI_PERIOD, MACD_SLOW, BBANDS_PERIOD, STOCH_K) + 1:
            return None
        if not HAS_TALIB:
            return None
        rsi = talib.RSI(prices, timeperiod=RSI_PERIOD)[-1]
        macd, signal, _ = talib.MACD(prices, fastperiod=MACD_FAST, slowperiod=MACD_SLOW, signalperiod=MACD_SIGNAL)
        macd, signal = macd[-1], signal[-1]
        upper, middle, lower = talib.BBANDS(prices, timeperiod=BBANDS_PERIOD, nbdevup=BBANDS_NBDEV, nbdevdn=BBANDS_NBDEV)
        upper, middle, lower = upper[-1], middle[-1], lower[-1]
        slowk, slowd = talib.STOCH(prices, prices, prices, fastk_period=STOCH_K, slowk_period=STOCH_D, slowd_period=STOCH_SLOWD)
        slowk, slowd = slowk[-1], slowd[-1]
        return {
            "rsi": rsi,
            "macd": macd,
            "macd_signal": signal,
            "bb_upper": upper,
            "bb_middle": middle,
            "bb_lower": lower,
            "stoch_k": slowk,
            "stoch_d": slowd
        }

    def update_price_mean(self, coin, price):
        state = self.get_strategy_state(coin)
        self.update_price_data(coin, price)
        if state["price_mean"] == 0:
            state["price_mean"] = price
        else:
            state["price_mean"] = (state["price_mean"] * state["no"] + price) / (state["no"] + 1)
        state["no"] += 1

    def select_best_strategy(self, coin):
        state = self.get_strategy_state(coin)
        epsilon = 0.3
        if random.random() < epsilon:
            best_strategy = random.choice(self.available_strategies)
        else:
            normalized_scores = {
                strat: self.strategy_performance[coin][strat] / (self.strategy_trade_count[coin][strat] or 1)
                for strat in self.strategy_performance[coin]
            }
            best_strategy = max(normalized_scores, key=normalized_scores.get)
        state["active_strategy"] = best_strategy
        logging.info(f"{coin} - Selected strategy: {best_strategy}")
        return best_strategy

    def mean_reversion_strategy(self, coin, price, indicators):
        state = self.get_strategy_state(coin)
        if state["no"] <= self.lookback_period:
            return "HOLD"
        self.update_trailing_stop(coin, price)
        if state["position_status"] == "HOLDING":
            if state["buy_timestamp"] and time.time() - state["buy_timestamp"] >= 86400:
                logging.info(f"{coin} - Time-based Sell Triggered at {price:.6f} (held >24h)")
                return "SELL"
            if state["stop_loss_price"] and price <= state["stop_loss_price"]:
                logging.info(f"{coin} - Stop Loss Triggered at {price:.6f}")
                return "SELL"
            if state["take_profit_price"] and price >= state["take_profit_price"]:
                logging.info(f"{coin} - Take Profit Triggered at {price:.6f}")
                return "SELL"
            if self.check_trailing_stop(coin, price):
                return "SELL"
        if state["price_mean"] > price and state["position_status"] == "CASH":
            signal = "BUY"
            state["position_status"] = "HOLDING"
            self.set_risk_levels(coin, price * 1.001)
            state["highest_price"] = price
            state["trailing_stop_price"] = price * (1 - state["trailing_pct"])
            logging.info(f"{coin} - BUY Signal (Mean Reversion): Price {price:.6f} below Mean {state['price_mean']:.6f}")
        elif price > state["price_mean"] and state["position_status"] == "HOLDING":
            signal = "SELL"
            state["position_status"] = "CASH"
            profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
            logging.info(f"{coin} - SELL Signal (Mean Reversion): Profit {profit_pct:.2f}%")
            state["buy_price"] = None
            state["stop_loss_price"] = None
            state["take_profit_price"] = None
            state["highest_price"] = None
            state["trailing_stop_price"] = None
        else:
            signal = "HOLD"
        return signal

    def macd_crossover_strategy(self, coin, price, indicators):
        state = self.get_strategy_state(coin)
        if not indicators or state["no"] <= self.lookback_period:
            return "HOLD"
        self.update_trailing_stop(coin, price)
        if state["position_status"] == "HOLDING":
            if price <= state["stop_loss_price"]:
                logging.info(f"{coin} - Stop Loss Triggered at {price:.6f}")
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (MACD): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
            if price >= state["take_profit_price"]:
                logging.info(f"{coin} - Take Profit Triggered at {price:.6f}")
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (MACD): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
            if self.check_trailing_stop(coin, price):
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (MACD): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
        macd = indicators["macd"]
        signal_line = indicators["macd_signal"]
        rsi = indicators["rsi"]
        if macd > signal_line and rsi < RSI_OVERBOUGHT and state["position_status"] == "CASH":
            signal = "BUY"
            state["position_status"] = "HOLDING"
            self.set_risk_levels(coin, price * 1.001)
            state["highest_price"] = price
            state["trailing_stop_price"] = price * (1 - state["trailing_pct"])
            logging.info(f"{coin} - BUY Signal (MACD): MACD {macd:.6f} > Signal {signal_line:.6f}, RSI {rsi:.2f}")
        elif macd < signal_line and rsi > RSI_OVERSOLD and state["position_status"] == "HOLDING":
            signal = "SELL"
            state["position_status"] = "CASH"
            profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
            logging.info(f"{coin} - SELL Signal (MACD): MACD {macd:.6f} < Signal {signal_line:.6f}, RSI {rsi:.2f}, Profit {profit_pct:.2f}%")
            state["buy_price"] = None
            state["stop_loss_price"] = None
            state["take_profit_price"] = None
            state["highest_price"] = None
            state["trailing_stop_price"] = None
        else:
            signal = "HOLD"
        return signal

    def rsi_strategy(self, coin, price, indicators):
        state = self.get_strategy_state(coin)
        if not indicators or state["no"] <= self.lookback_period:
            return "HOLD"
        self.update_trailing_stop(coin, price)
        if state["position_status"] == "HOLDING":
            if price <= state["stop_loss_price"]:
                logging.info(f"{coin} - Stop Loss Triggered at {price:.6f}")
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (RSI): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
            if price >= state["take_profit_price"]:
                logging.info(f"{coin} - Take Profit Triggered at {price:.6f}")
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (RSI): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
            if self.check_trailing_stop(coin, price):
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (RSI): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
        rsi = indicators["rsi"]
        stoch_k = indicators["stoch_k"]
        stoch_d = indicators["stoch_d"]
        if rsi < RSI_OVERSOLD and stoch_k < 20 and stoch_k > stoch_d and state["position_status"] == "CASH":
            signal = "BUY"
            state["position_status"] = "HOLDING"
            self.set_risk_levels(coin, price * 1.001)
            state["highest_price"] = price
            state["trailing_stop_price"] = price * (1 - state["trailing_pct"])
            logging.info(f"{coin} - BUY Signal (RSI): RSI {rsi:.2f}, Stoch K {stoch_k:.2f}, Stoch D {stoch_d:.2f}")
        elif rsi > RSI_OVERBOUGHT and stoch_k > 80 and stoch_k < stoch_d and state["position_status"] == "HOLDING":
            signal = "SELL"
            state["position_status"] = "CASH"
            profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
            logging.info(f"{coin} - SELL Signal (RSI): RSI {rsi:.2f}, Stoch K {stoch_k:.2f}, Stoch D {stoch_d:.2f}, Profit {profit_pct:.2f}%")
            state["buy_price"] = None
            state["stop_loss_price"] = None
            state["take_profit_price"] = None
            state["highest_price"] = None
            state["trailing_stop_price"] = None
        else:
            signal = "HOLD"
        return signal

    def bollinger_bands_strategy(self, coin, price, indicators):
        state = self.get_strategy_state(coin)
        if not indicators or state["no"] <= self.lookback_period:
            return "HOLD"
        self.update_trailing_stop(coin, price)
        if state["position_status"] == "HOLDING":
            if price <= state["stop_loss_price"]:
                logging.info(f"{coin} - Stop Loss Triggered at {price:.6f}")
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (BBands): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
            if price >= state["take_profit_price"]:
                logging.info(f"{coin} - Take Profit Triggered at {price:.6f}")
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (BBands): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
            if self.check_trailing_stop(coin, price):
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (BBands): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
        bb_upper = indicators["bb_upper"]
        bb_lower = indicators["bb_lower"]
        rsi = indicators["rsi"]
        if price < bb_lower and rsi < RSI_OVERSOLD and state["position_status"] == "CASH":
            signal = "BUY"
            state["position_status"] = "HOLDING"
            self.set_risk_levels(coin, price * 1.001)
            state["highest_price"] = price
            state["trailing_stop_price"] = price * (1 - state["trailing_pct"])
            logging.info(f"{coin} - BUY Signal (BBands): Price {price:.6f} < Lower {bb_lower:.6f}, RSI {rsi:.2f}")
        elif price > bb_upper and rsi > RSI_OVERBOUGHT and state["position_status"] == "HOLDING":
            signal = "SELL"
            state["position_status"] = "CASH"
            profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
            logging.info(f"{coin} - SELL Signal (BBands): Price {price:.6f} > Upper {bb_upper:.6f}, RSI {rsi:.2f}, Profit {profit_pct:.2f}%")
            state["buy_price"] = None
            state["stop_loss_price"] = None
            state["take_profit_price"] = None
            state["highest_price"] = None
            state["trailing_stop_price"] = None
        else:
            signal = "HOLD"
        return signal

    def combined_strategy(self, coin, price, indicators):
        state = self.get_strategy_state(coin)
        if not indicators or state["no"] <= self.lookback_period:
            return "HOLD"
        self.update_trailing_stop(coin, price)
        if state["position_status"] == "HOLDING":
            if price <= state["stop_loss_price"]:
                logging.info(f"{coin} - Stop Loss Triggered at {price:.6f}")
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (Combined): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
            if price >= state["take_profit_price"]:
                logging.info(f"{coin} - Take Profit Triggered at {price:.6f}")
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (Combined): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
            if self.check_trailing_stop(coin, price):
                signal = "SELL"
                state["position_status"] = "CASH"
                profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
                logging.info(f"{coin} - SELL Signal (Combined): Profit {profit_pct:.2f}%")
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return signal
        signals = [
            self.macd_crossover_strategy(coin, price, indicators),
            self.rsi_strategy(coin, price, indicators),
            self.bollinger_bands_strategy(coin, price, indicators)
        ]
        buy_count = signals.count("BUY")
        sell_count = signals.count("SELL")
        if buy_count >= 2 and state["position_status"] == "CASH":
            signal = "BUY"
            state["position_status"] = "HOLDING"
            self.set_risk_levels(coin, price * 1.001)
            state["highest_price"] = price
            state["trailing_stop_price"] = price * (1 - state["trailing_pct"])
            logging.info(f"{coin} - BUY Signal (Combined): {buy_count}/3 strategies agree")
        elif sell_count >= 2 and state["position_status"] == "HOLDING":
            signal = "SELL"
            state["position_status"] = "CASH"
            profit_pct = ((price / state["buy_price"]) - 1) * 100 if state["buy_price"] else 0
            logging.info(f"{coin} - SELL Signal (Combined): {sell_count}/3 strategies agree, Profit {profit_pct:.2f}%")
            state["buy_price"] = None
            state["stop_loss_price"] = None
            state["take_profit_price"] = None
            state["highest_price"] = None
            state["trailing_stop_price"] = None
        else:
            signal = "HOLD"
        return signal

    def update_strategy_performance(self, coin, strategy, signal, profit_pct=0):
        if coin not in self.strategy_performance:
            self.strategy_performance[coin] = {strat: 0.1 for strat in self.available_strategies}
            self.strategy_trade_count[coin] = {strat: 1 for strat in self.available_strategies}
        if signal == "SELL" and profit_pct:
            self.strategy_performance[coin][strategy] += profit_pct
            self.strategy_trade_count[coin][strategy] += 1
        elif signal == "BUY":
            self.strategy_performance[coin][strategy] += 0.1
            self.strategy_trade_count[coin][strategy] += 1
        decay_factor = 0.99
        for strat in self.strategy_performance[coin]:
            self.strategy_performance[coin][strat] *= decay_factor

    def generate_signal(self, coin, price):
        state = self.get_strategy_state(coin)
        indicators = self.calculate_indicators(coin)
        if indicators is None:
            logging.info(f"{coin} - Insufficient price data for indicators, defaulting to HOLD")
            return "HOLD"
        active_strategy = self.select_best_strategy(coin)
        signals = {
            "mean_reversion": self.mean_reversion_strategy,
            "macd_crossover": self.macd_crossover_strategy,
            "rsi_strategy": self.rsi_strategy,
            "bollinger_bands": self.bollinger_bands_strategy,
            "combined": self.combined_strategy
        }
        signal = signals[active_strategy](coin, price, indicators)
        if signal == "SELL" and state["position_status"] == "HOLDING" and state["buy_price"]:
            profit_pct = ((price / state["buy_price"]) - 1) * 100
            self.update_strategy_performance(coin, active_strategy, signal, profit_pct)
        elif signal == "BUY":
            self.update_strategy_performance(coin, active_strategy, signal)
        logging.info(f"{coin} - Price: {price:.6f} | Strategy: {active_strategy} | Signal: {signal}")
        return signal

# --- RISK MANAGEMENT ---
class RiskManager:
    def __init__(self):
        self.portfolio_values = []

    def update_portfolio(self, value):
        self.portfolio_values.append(value)

    def calculate_sharpe_ratio(self):
        if len(self.portfolio_values) < 2:
            return 0
        returns = np.diff(self.portfolio_values) / self.portfolio_values[:-1]
        returns_excess = returns - RISK_FREE_RATE
        std_dev = np.std(returns)
        if std_dev == 0:
            return 0
        return np.mean(returns_excess) / std_dev

# --- SIMULATION BOT ---
class SimulationBot:
    def __init__(self, strategy, risk_manager, api_client, coin_selector, initial_cash):
        self.strategy = strategy
        self.risk_manager = risk_manager
        self.api_client = api_client
        self.coin_selector = coin_selector
        self.cash = Decimal(str(initial_cash))
        self.holdings = {}
        self.entry_prices = {}
        self.buy_trades = {}
        self.buy_trade_values = {}
        self.buy_timestamps = {}
        self.sell_trades = 0
        self.sell_triggers = {
            "stop_loss": 0,
            "take_profit": 0,
            "time_based": 0,
            "indicator": 0
        }
        self.initial_portfolio_value = Decimal(str(initial_cash))
        self.trade_count = 0
        self.profitable_trades = 0
        self.trade_log_count = 0
        self.api_order_count = 0
        self.successful_api_orders = 0
        for coin, _, _ in self.coin_selector.select_coins(self.api_client.get_ticker()):
            self.holdings[coin] = Decimal('0')
            self.buy_trades[coin] = 0
            self.buy_trade_values[coin] = Decimal('0')
            self.entry_prices[coin] = []
            self.buy_timestamps[coin] = None
            self.strategy.get_strategy_state(coin)

    def calculate_resistance(self):
        return min(BASE_RESISTANCE + self.trade_count * RESISTANCE_SCALING_FACTOR, 5.0)

    def get_open_trades_count(self):
        return sum(1 for amount in self.holdings.values() if amount > 0)

    def update_portfolio_value(self, prices):
        if not prices:
            logging.warning("No price data available for portfolio update.")
            return self.cash
        portfolio_value = self.cash
        for coin, amount in self.holdings.items():
            price = Decimal(str(prices.get(coin, 0)))
            if price == 0:
                logging.warning(f"No price data for {coin}, assuming price 0.")
            portfolio_value += amount * price
        if portfolio_value < 0:
            logging.error("Portfolio value negative. Halting trading.")
            raise ValueError("Insolvency detected")
        self.risk_manager.update_portfolio(float(portfolio_value))
        return portfolio_value

    def calculate_trade_amount(self, price, portfolio_value, score, total_score, current_position_value, coin):
        score_weight = Decimal(str(score)) / Decimal(str(total_score)) if total_score > 0 else Decimal('1.0')
        risk_amount = Decimal(str(portfolio_value)) * Decimal(str(POSITION_SIZE_PCT)) * score_weight
        available_risk = max(Decimal('0'), Decimal(str(portfolio_value)) * Decimal(str(MAX_PORTFOLIO_RISK)) - Decimal(str(current_position_value)))
        risk_amount = min(risk_amount, available_risk)
        max_trade_value = Decimal(str(portfolio_value)) * Decimal(str(MAX_TRADE_VALUE_PCT))
        remaining_trade_value = max_trade_value - self.buy_trade_values.get(coin, Decimal('0'))
        trade_value = min(risk_amount, remaining_trade_value)
        price_history = read_price_history(coin)
        prices = np.array([float(record["price"]) for record in price_history[-10:]]) if len(price_history) >= 10 else []
        try:
            mean_price = np.mean(prices)
            volatility = Decimal(str(np.std(prices) / mean_price)) if len(prices) >= 10 and mean_price != 0 else Decimal('0.03')
        except Exception as e:
            logging.warning(f"Error calculating volatility for {coin}: {e}. Using fallback volatility.")
            volatility = Decimal('0.03')
        if volatility < Decimal('0.02'):
            max_trade_value *= Decimal('1.33')
        elif volatility > Decimal('0.05'):
            max_trade_value *= Decimal('0.67')
        trade_value = min(trade_value, max_trade_value - self.buy_trade_values.get(coin, Decimal('0')))
        trade_qty = trade_value / Decimal(str(price))
        trade_qty = trade_qty.quantize(Decimal('0.00000001'), rounding=ROUND_DOWN)
        return trade_qty

    def execute_trade(self, coin, pair, signal, price, trade_amount):
        logging.info(f"🎯 EXECUTING {signal} TRADE: {trade_amount} {coin} at {price}")
        api_response = self.api_client.place_order(coin, signal, int(trade_amount) if trade_amount > 1 else trade_amount)
        self.api_order_count += 1
        if api_response and api_response.get("Success"):
            self.successful_api_orders += 1
            order_id = api_response.get("OrderId", "N/A")
            logging.info(f"✅ API ORDER SUCCESS: {signal} {trade_amount} {coin} - Order ID: {order_id}")
            return api_response
        else:
            error_msg = api_response.get("Message", "Unknown error") if api_response else "No API response"
            logging.error(f"❌ API ORDER FAILED: {signal} {trade_amount} {coin} - Error: {error_msg}")
            return None

    def simulate_trade(self, coin, pair, signal, price, score, total_score, prices):
        portfolio_value = self.update_portfolio_value(prices)
        current_position_value = sum(
            amount * Decimal(str(prices.get(c, 0))) 
            for c, amount in self.holdings.items() if amount > 0)
        trade_amount = self.calculate_trade_amount(price, portfolio_value, score, total_score, 
                                                  current_position_value, coin)
        if trade_amount <= 0:
            logging.info(f"{coin} - Trade amount {trade_amount} is not positive, skipping trade.")
            return
        price_decimal = Decimal(str(price))
        trade_amount = Decimal(str(trade_amount))
        if coin not in self.holdings:
            self.holdings[coin] = Decimal('0')
        if coin not in self.entry_prices:
            self.entry_prices[coin] = []
        if coin not in self.buy_trades:
            self.buy_trades[coin] = 0
        if coin not in self.buy_trade_values:
            self.buy_trade_values[coin] = Decimal('0')
        if coin not in self.buy_timestamps:
            self.buy_timestamps[coin] = None
        timestamp = datetime.now()
        append_price_history(coin, timestamp, float(price_decimal))
        state = self.strategy.get_strategy_state(coin)
        if self.holdings[coin] == 0 and state["position_status"] == "HOLDING":
            state["position_status"] = "CASH"
            state["buy_price"] = None
            state["stop_loss_price"] = None
            state["take_profit_price"] = None
            state["highest_price"] = None
            state["trailing_stop_price"] = None
        if signal == "BUY":
            if self.buy_trades[coin] > 0 or self.holdings[coin] > 0:
                logging.info(f"{coin} - BUY signal ignored - already holding position (buy_trades: {self.buy_trades[coin]}, holdings: {self.holdings[coin]})")
                return
            self.strategy.set_risk_levels(coin, float(price) * 1.001)
            take_profit_price = Decimal(str(state["take_profit_price"])) if state["take_profit_price"] else Decimal('0')
            predicted_profit_pct = ((take_profit_price / price_decimal - Decimal('1')) * Decimal('100') - 
                                   Decimal(str(BUYING_COMMISSION + SELLING_COMMISSION)) * Decimal('100'))
            resistance = Decimal(str(self.calculate_resistance()))
            if predicted_profit_pct <= resistance:
                logging.info(f"{coin} - BUY signal ignored - predicted profit {predicted_profit_pct:.2f}% <= resistance {resistance:.2f}%")
                state["position_status"] = "CASH"
                state["buy_price"] = None
                state["stop_loss_price"] = None
                state["take_profit_price"] = None
                state["highest_price"] = None
                state["trailing_stop_price"] = None
                return
            trade_value = trade_amount * price_decimal
            commission = trade_value * Decimal(str(BUYING_COMMISSION))
            total_cost = trade_value + commission
            if self.cash >= total_cost and self.get_open_trades_count() < MAX_OPEN_TRADES:
                if current_position_value + trade_value <= portfolio_value * Decimal(str(MAX_PORTFOLIO_RISK)):
                    api_response = self.execute_trade(coin, pair, "BUY", float(price), float(trade_amount))
                    if api_response and api_response.get("Success"):
                        self.holdings[coin] += trade_amount
                        self.buy_trade_values[coin] += trade_value
                        self.cash -= total_cost
                        self.entry_prices[coin].append(float(price))
                        self.buy_trades[coin] = 1
                        self.buy_timestamps[coin] = time.time()
                        self.trade_count += 1
                        trade = {
                            "timestamp": datetime.now(),
                            "action": "BUY",
                            "coin": coin,
                            "pair": pair,
                            "price": float(price),
                            "amount": float(trade_amount),
                            "cash_spent": float(trade_value),
                            "commission": float(commission),
                            "total_cost": float(total_cost),
                            "cash_balance": float(self.cash),
                            "order_id": api_response.get("OrderId", "N/A"),
                            "api_response": str(api_response)
                        }
                        append_trade_to_file(trade, trade_num=self.trade_log_count)
                        self.trade_log_count += 1
                        self.coin_selector.update_trade_history(coin, trade)
                        logging.info(f"✅ BUY EXECUTED: {trade_amount} {coin} at {price}, Value: {trade_value:.2f}, "
                                    f"Commission: {commission:.2f}, Total Cost: {total_cost:.2f}, "
                                    f"Predicted Profit: {predicted_profit_pct:.2f}% > Resistance {resistance:.2f}%")
                        logging.info(f"Portfolio Value after BUY: {portfolio_value:.2f}")
                    else:
                        logging.error(f"❌ BUY FAILED: API call failed for {coin}")
                        state["position_status"] = "CASH"
                        state["buy_price"] = None
                        state["stop_loss_price"] = None
                        state["take_profit_price"] = None
                        state["highest_price"] = None
                        state["trailing_stop_price"] = None
                else:
                    logging.info(f"{coin} - BUY signal ignored - exceeds portfolio risk limit")
            else:
                logging.info(f"{coin} - BUY signal ignored - insufficient cash or max trades reached")
        elif signal == "SELL" and self.holdings.get(coin, 0) >= trade_amount and trade_amount > 0:
            trigger = "indicator"
            if state["buy_timestamp"] and state["buy_price"] and time.time() - state["buy_timestamp"] >= 86400:
                trigger = "time_based"
            elif float(price_decimal) <= state["stop_loss_price"]:
                trigger = "stop_loss"
            elif float(price_decimal) >= state["take_profit_price"]:
                trigger = "take_profit"
            elif self.strategy.check_trailing_stop(coin, float(price_decimal)):
                trigger = "trailing_stop"
            self.sell_triggers[trigger] += 1
            sale_amount = trade_amount * price_decimal
            commission = sale_amount * Decimal(str(SELLING_COMMISSION))
            net_proceeds = sale_amount - commission
            api_response = self.execute_trade(coin, pair, "SELL", float(price), float(trade_amount))
            if api_response and api_response.get("Success"):
                self.holdings[coin] -= trade_amount
                self.cash += net_proceeds
                self.trade_count += 1
                self.sell_trades += 1
                self.buy_trades[coin] = 0
                self.buy_trade_values[coin] = Decimal('0')
                self.buy_timestamps[coin] = None
                if self.entry_prices[coin]:
                    entry_price = Decimal(str(self.entry_prices[coin].pop(0)))
                    buy_cost = trade_amount * entry_price * (Decimal('1') + Decimal(str(BUYING_COMMISSION)))
                    profit = net_proceeds - buy_cost
                    profit_pct = float((net_proceeds / buy_cost - Decimal('1')) * Decimal('100')) if buy_cost != 0 else 0
                    trade = {
                        "timestamp": datetime.now(),
                        "action": "SELL",
                        "coin": coin,
                        "pair": pair,
                        "price": float(price),
                        "amount": float(trade_amount),
                        "cash_received": float(sale_amount),
                        "commission": float(commission),
                        "net_proceeds": float(net_proceeds),
                        "cash_balance": float(self.cash),
                        "profit_pct": profit_pct,
                        "trigger": trigger,
                        "order_id": api_response.get("OrderId", "N/A"),
                        "api_response": str(api_response)
                    }
                    if profit > 0:
                        self.profitable_trades += 1
                    logging.info(f"{coin} - SELL Trigger: {trigger}, Profit: {profit_pct:.2f}%")
                    self.strategy.update_strategy_performance(coin, state["active_strategy"], "SELL", profit_pct)
                else:
                    trade = {
                        "timestamp": datetime.now(),
                        "action": "SELL",
                        "coin": coin,
                        "pair": pair,
                        "price": float(price),
                        "amount": float(trade_amount),
                        "cash_received": float(sale_amount),
                        "commission": float(commission),
                        "net_proceeds": float(net_proceeds),
                        "cash_balance": float(self.cash),
                        "trigger": trigger,
                        "order_id": api_response.get("OrderId", "N/A"),
                        "api_response": str(api_response)
                    }
                append_trade_to_file(trade, trade_num=self.trade_log_count)
                self.trade_log_count += 1
                self.coin_selector.update_trade_history(coin, trade)
                logging.info(f"✅ SELL EXECUTED: {trade_amount} {coin} at {price}, Received: {sale_amount:.2f}, "
                            f"Commission: {commission:.2f}, Net: {net_proceeds:.2f}")
                logging.info(f"Portfolio Value after SELL: {portfolio_value:.2f}")
            else:
                logging.error(f"❌ SELL FAILED: API call failed for {coin}")

    def run_simulation(self):
        logging.info("Starting multi-coin simulation (runs until manually stopped)...")
        initial_portfolio_value = self.cash
        logging.info(f"Initial Portfolio Value: {initial_portfolio_value:.2f}")
        last_metrics_time = time.time()
        last_api_stats_time = time.time()
        try:
            while True:
                try:
                    ticker_data = self.api_client.get_ticker()
                    if not ticker_data or not ticker_data.get("Success"):
                        logging.error("Failed to fetch ticker data")
                        time.sleep(FETCH_INTERVAL)
                        continue
                    selected_coins = self.coin_selector.select_coins(ticker_data)
                    logging.info(f"Processing {len(selected_coins)} coins: {[c for c, p, s in selected_coins]}")
                    prices = {}
                    for coin, pair, score in selected_coins:
                        try:
                            if pair in ticker_data["Data"]:
                                price = float(ticker_data["Data"][pair]["LastPrice"])
                                prices[coin] = price
                                current_time = datetime.now()
                                logging.info(f"Time: {current_time} | Coin: {coin} | Price: {price} | Score: {score:.2f}")
                                self.strategy.update_price_mean(coin, price)
                                signal = self.strategy.generate_signal(coin, price)
                                logging.info(f"{coin} - Signal: {signal}")
                                if signal in ["BUY", "SELL"]:
                                    total_score = sum(s for _, _, s in selected_coins)
                                    self.simulate_trade(coin, pair, signal, price, score, total_score, prices)
                            else:
                                logging.warning(f"No ticker data for {pair}")
                            time.sleep(0.5)
                        except Exception as e:
                            logging.error(f"Error processing {coin}: {e}")
                    portfolio_value = self.update_portfolio_value(prices)
                    active_positions = sum(1 for amount in self.holdings.values() if amount > 0)
                    if time.time() - last_api_stats_time >= 1800:
                        api_stats = self.api_client.get_api_stats()
                        logging.info(f"📊 API STATS: Total calls: {api_stats['total_calls']}, "
                                   f"Successful orders: {api_stats['successful_orders']}, "
                                   f"Failed orders: {api_stats['failed_orders']}, "
                                   f"Success rate: {api_stats['success_rate']:.1f}%")
                        logging.info(f"🤖 BOT STATS: API orders attempted: {self.api_order_count}, "
                                   f"Successful: {self.successful_api_orders}, "
                                   f"Bot success rate: {(self.successful_api_orders/max(1,self.api_order_count))*100:.1f}%")
                        last_api_stats_time = time.time()
                    if time.time() - last_metrics_time >= 3600:
                        logging.info(f"Sell Trigger Metrics: {self.sell_triggers}")
                        last_metrics_time = time.time()
                    logging.info(f"Portfolio Value: {portfolio_value:.2f}, Active Positions: {active_positions}")
                except Exception as e:
                    logging.error(f"Error in simulation loop: {e}")
                time.sleep(FETCH_INTERVAL)
        except KeyboardInterrupt:
            return self.finalize_simulation_results()
    def finalize_simulation_results(self):
        """
        Finalizes the simulation by closing all open positions, syncing the dashboard, and logging final results.
        Returns final portfolio value and Sharpe ratio.
        """
        logging.info("Bot interrupted by user. Closing all open positions...")
        final_prices = {}
        for coin, amount in list(self.holdings.items()):
            if amount > 0:
                try:
                    pair = next((p for c, p, _ in self.coin_selector.select_coins(self.api_client.get_ticker()) if c == coin), None)
                    if not pair:
                        logging.error(f"No pair found for {coin} during final sell")
                        continue
                    price_history = read_price_history(coin)
                    lookback_samples = min(len(price_history), int(60 / FETCH_INTERVAL))
                    recent_prices = [float(record["price"]) for record in price_history[-lookback_samples:]] if price_history else []
                    highest_price = max(recent_prices) if recent_prices else 0
                    ticker_data = self.api_client.get_ticker(pair=pair)
                    if ticker_data and ticker_data.get("Success"):
                        current_price = float(ticker_data["Data"][pair]["LastPrice"])
                        highest_price = max(highest_price, current_price) if highest_price else current_price
                    if highest_price == 0 and self.entry_prices[coin]:
                        highest_price = self.entry_prices[coin][-1]
                        logging.warning(f"No recent price data for {coin}, using last entry price: {highest_price}")
                    final_prices[coin] = highest_price
                    price = Decimal(str(highest_price))
                    api_response = self.execute_trade(coin, pair, "SELL", float(price), self.api_client.get_balance()['SpotWallet'][coin]["Free"])
                    if api_response and api_response.get("Success"):
                        sale_amount = amount * price
                        commission = sale_amount * Decimal(str(SELLING_COMMISSION))
                        net_proceeds = sale_amount - commission
                        self.cash += net_proceeds
                        trade = {
                            "timestamp": datetime.now(),
                            "action": "FINAL_SELL",
                            "coin": coin,
                            "pair": pair,
                            "price": float(price),
                            "amount": float(amount),
                            "cash_received": float(sale_amount),
                            "commission": float(commission),
                            "net_proceeds": float(net_proceeds),
                            "cash_balance": float(self.cash),
                            "trigger": "final",
                            "order_id": api_response.get("OrderId", "N/A"),
                            "api_response": str(api_response)
                        }
                        append_trade_to_file(trade, trade_num=self.trade_log_count)
                        self.trade_log_count += 1
                        self.coin_selector.update_trade_history(coin, trade)
                        logging.info(f"✅ Final SELL: {amount} {coin} at {price:.2f}, Net Proceeds: {net_proceeds:.2f}")
                        self.holdings[coin] = Decimal('0')
                        self.buy_trades[coin] = 0
                        self.buy_trade_values[coin] = Decimal('0')
                    else:
                        logging.error(f"❌ Final SELL FAILED for {coin}")
                except Exception as e:
                    logging.error(f"Error during final sell for {coin}: {e}")
        logging.info("🔄 Performing final dashboard sync...")
        final_portfolio_value = self.update_portfolio_value(final_prices)
        sharpe_ratio = self.risk_manager.calculate_sharpe_ratio()
        api_stats = self.api_client.get_api_stats()
        logging.info("=" * 80)
        logging.info("FINAL SIMULATION RESULTS")
        logging.info("=" * 80)
        logging.info(f"Initial Portfolio Value: {self.initial_portfolio_value:.2f}")
        logging.info(f"Final Portfolio Value: {final_portfolio_value:.2f}")
        logging.info(f"Total Return: {((final_portfolio_value/self.initial_portfolio_value-1)*100):.2f}%")
        logging.info(f"Sharpe Ratio: {sharpe_ratio:.4f}")
        win_rate = (self.profitable_trades / self.sell_trades * 100) if self.sell_trades > 0 else 0
        logging.info(f"Win Rate: {win_rate:.2f}% ({self.profitable_trades}/{self.sell_trades})")
        logging.info(f"API Success Rate: {api_stats['success_rate']:.1f}%")
        logging.info(f"Total API Calls: {api_stats['total_calls']}")
        logging.info(f"Successful Orders: {api_stats['successful_orders']}")
        logging.info(f"Failed Orders: {api_stats['failed_orders']}")
        logging.info("=" * 80)
        return final_portfolio_value, sharpe_ratio

# --- UTILITY FUNCTIONS ---
def append_trade_to_file(trade, trade_num=None, initial_portfolio_value=None, final_portfolio_value=None, sharpe_ratio=None):
    try:
        ensure_data_directory()
        filename = os.path.join(DATA_DIR, "trade_log.txt")
        file_exists = os.path.exists(filename)
        with open(filename, "a") as file:
            if not file_exists:
                file.write(f"Trade Log - Started on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                file.write("=" * 80 + "\n\n")
                if initial_portfolio_value is not None:
                    file.write(f"Initial Portfolio Value: {initial_portfolio_value:.2f}\n")
                file.write(f"Coin-specific trade histories are saved in: {DATA_DIR}/trade_history_<coin>.json\n")
                file.write(f"Coin-specific price histories are saved in: {DATA_DIR}/price_history_<coin>.csv\n")
                file.write("DETAILED TRADE LOG:\n")
                file.write("-" * 50 + "\n")
            if final_portfolio_value is not None:
                file.write("=" * 80 + "\n")
                file.write(f"Simulation Terminated on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                file.write(f"Final Portfolio Value: {final_portfolio_value:.2f}\n")
                if sharpe_ratio is not None:
                    file.write(f"Sharpe Ratio: {sharpe_ratio:.4f}\n")
                file.write("=" * 80 + "\n\n")
            else:
                file.write(f"Trade #{trade_num + 1}:\n")
                file.write(f"  Timestamp: {trade['timestamp']}\n")
                file.write(f"  Action: {trade['action']}\n")
                file.write(f"  Coin: {trade['coin']}\n")
                file.write(f"  Pair: {trade['pair']}\n")
                file.write(f"  Price: {trade['price']:.2f}\n")
                file.write(f"  Amount: {trade['amount']}\n")
                if 'cash_spent' in trade:
                    file.write(f"  Cash Spent: {trade['cash_spent']:.2f}\n")
                    file.write(f"  Commission: {trade['commission']:.2f}\n")
                    file.write(f"  Total Cost: {trade['total_cost']:.2f}\n")
                if 'cash_received' in trade:
                    file.write(f"  Cash Received: {trade['cash_received']:.2f}\n")
                    file.write(f"  Commission: {trade['commission']:.2f}\n")
                    file.write(f"  Net Proceeds: {trade['net_proceeds']:.2f}\n")
                file.write(f"  Cash Balance: {trade['cash_balance']:.2f}\n")
                if 'profit_pct' in trade:
                    file.write(f"  Profit Percent: {trade['profit_pct']:.2f}%\n")
                if 'trigger' in trade:
                    file.write(f"  Trigger: {trade['trigger']}\n")
                if 'order_id' in trade:
                    file.write(f"  Order ID: {trade['order_id']}\n")
                file.write("-" * 50 + "\n")
    except Exception as e:
        logging.error(f"Failed to append trade to file: {e}")

# --- MAIN EXECUTION ---
def main():
    # Set up signal handlers for graceful shutdown
    import signal as signal_module
    
    def signal_handler(signum, frame):
        logging.info(f"Received signal {signum}. Shutting down gracefully...")
        raise KeyboardInterrupt
    
    signal_module.signal(signal_module.SIGTERM, signal_handler)
    signal_module.signal(signal_module.SIGINT, signal_handler)
    
    try:
        api_client = RoostooAPIClient(API_KEY, API_SECRET)
        list_of_coins = api_client.list_of_coins()
        coin_selector = CoinSelector(api_client, list_of_coins)
        strategy = AutonomousStrategy()
        risk_manager = RiskManager()
        balance_data = api_client.get_balance()
        try:
            initial_cash = balance_data["SpotWallet"]["USD"]["Free"] + balance_data["SpotWallet"]["USD"]["Lock"]
            logging.info(f"Initial balance fetched from API: {initial_cash}")
        except (KeyError, TypeError, ValueError) as e:
            logging.error(f"Error parsing API balance: {e}. Using default balance of 10000.")
            initial_cash = 10000
        bot = SimulationBot(strategy, risk_manager, api_client, coin_selector, initial_cash=initial_cash)
        bot.run_simulation()
    except KeyboardInterrupt:
        logging.info("Trading bot stopped by user or system signal")
    except Exception as e:
        logging.error(f"Unexpected error in main: {e}")
        raise

if __name__ == "__main__":
    main()