# Save as api_server.py
from fastapi import FastAPI
from fastapi import WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
import sys
import os
import subprocess
import signal
from typing import Optional
from lib import trading_api
try:
    import psutil  # type: ignore
    HAS_PSUTIL = True
except Exception:
    HAS_PSUTIL = False

app = FastAPI()

# Global variable to track the trading bot process (for current runtime only)
trading_bot_process: Optional[subprocess.Popen] = None

# Persistent PID file utilities
def _logs_dir() -> str:
    work_dir = os.path.dirname(__file__)
    logs_dir = os.path.join(work_dir, "logs")
    os.makedirs(logs_dir, exist_ok=True)
    return logs_dir

def _pid_file_path() -> str:
    return os.path.join(_logs_dir(), "bot.pid")

def _write_pid(pid: int) -> None:
    try:
        with open(_pid_file_path(), "w") as f:
            f.write(str(pid))
    except Exception:
        pass

def _read_pid() -> Optional[int]:
    try:
        with open(_pid_file_path(), "r") as f:
            content = f.read().strip()
            return int(content) if content else None
    except Exception:
        return None

def _clear_pid() -> None:
    try:
        if os.path.exists(_pid_file_path()):
            os.remove(_pid_file_path())
    except Exception:
        pass

def _is_process_running(pid: int) -> bool:
    if not pid:
        return False
    if HAS_PSUTIL:
        try:
            p = psutil.Process(pid)
            return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
        except Exception:
            return False
    else:
        # Fallback: sending signal 0 checks existence on POSIX; on Windows this will raise
        try:
            if os.name == "nt":
                # Best-effort: OpenProcess would be ideal; without psutil, assume not running
                return False
            else:
                os.kill(pid, 0)
                return True
        except Exception:
            return False

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/balance")
def balance():
    # return trading_api.get_ex_info()
    sum=0
    get_balance = trading_api.get_balance()
    get_ticker = trading_api.get_ticker()
    result={}
    for i in get_balance["SpotWallet"]:
        try:
            result[i]=(get_balance["SpotWallet"][i]["Free"] * get_ticker["Data"][i+'/USD']["LastPrice"])
        except Exception as e:
            print("Error:", e)
    result['USD'] = get_balance["SpotWallet"]["USD"]["Free"]
    return result


@app.websocket("/ws/portfolio")
async def portfolio_ws(ws: WebSocket):
    # Accept the WebSocket connection
    await ws.accept()
    try:
        # Periodically send portfolio value computed from current balances and tickers
        # Basic loop with sleep to avoid blocking
        import asyncio
        while True:
            try:
                bal = trading_api.get_balance()
                tick = trading_api.get_ticker()
                # Compute portfolio USD value
                total_value = 0.0
                breakdown = {}
                spot = bal.get("SpotWallet", {}) if isinstance(bal, dict) else {}
                for symbol, wallet in spot.items():
                    try:
                        free_amount = float(wallet.get("Free", 0))
                        if symbol == "USD":
                            usd_val = free_amount
                        else:
                            pair = f"{symbol}/USD"
                            last = float(
                                tick.get("Data", {}).get(pair, {}).get("LastPrice", 0.0)
                            )
                            usd_val = free_amount * last
                        breakdown[symbol] = usd_val
                        total_value += usd_val
                    except Exception:
                        # Skip malformed entries
                        continue

                payload = {
                    "t": __import__("time").time(),
                    "portfolio_value": total_value,
                    "breakdown": breakdown,
                }
                await ws.send_json(payload)
            except Exception as e:
                # Send minimal error info; continue loop
                try:
                    await ws.send_json({"error": str(e)})
                except Exception:
                    pass
            # throttle
            await asyncio.sleep(2)
    except WebSocketDisconnect:
        # Client disconnected gracefully
        return

@app.post("/start-bot")
def start_bot():
    global trading_bot_process

    # Check persisted PID first (survives server reloads)
    existing_pid = _read_pid()
    if existing_pid and _is_process_running(existing_pid):
        return {"status": "success", "message": "Trading bot already running", "pid": existing_pid}

    # Check in-memory process (same runtime)
    if trading_bot_process and trading_bot_process.poll() is None:
        _write_pid(trading_bot_process.pid)
        return {"status": "success", "message": "Trading bot already running", "pid": trading_bot_process.pid}

    try:
        # Get the path to new.py
        script_path = os.path.join(os.path.dirname(__file__), "new.py")
        work_dir = os.path.dirname(__file__)
        logs_dir = _logs_dir()
        log_path = os.path.join(logs_dir, "bot.log")
        
        # Start the trading bot process
        log_file = open(log_path, "a", buffering=1)
        popen_kwargs = {
            "cwd": work_dir,
            "stdout": log_file,
            "stderr": log_file,
            "text": True,
            "close_fds": True if os.name != "nt" else False,
        }

        if os.name == "nt":
            # Detach so it survives parent (uvicorn) reloads
            DETACHED_PROCESS = 0x00000008
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            popen_kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            # Start a new session/process group
            popen_kwargs["preexec_fn"] = os.setsid

        trading_bot_process = subprocess.Popen([sys.executable, script_path], **popen_kwargs)

        # Persist PID to survive server restarts
        _write_pid(trading_bot_process.pid)
        
        return {"status": "success", "message": "Trading bot started successfully", "pid": trading_bot_process.pid}
    except Exception as e:
        return {"status": "error", "message": f"Failed to start trading bot: {str(e)}"}

@app.post("/stop-bot")
def stop_bot():
    global trading_bot_process

    # Prefer persisted PID
    pid = _read_pid()
    running = _is_process_running(pid) if pid else False

    if not running:
        # Fall back to in-memory process handle
        if not trading_bot_process or trading_bot_process.poll() is not None:
            _clear_pid()
            return {"status": "error", "message": "Trading bot is not running"}
        pid = trading_bot_process.pid

    try:
        # Try graceful termination
        if os.name == "nt":
            try:
                # First try SIGINT to allow graceful shutdown with finalize_simulation_results()
                os.kill(pid, signal.SIGINT)
                # Wait for the bot to complete finalize_simulation_results() without timeout
                if HAS_PSUTIL:
                    try:
                        p = psutil.Process(pid)
                        p.wait()  # Wait indefinitely until process exits
                    except Exception:
                        # If psutil fails, fall back to CTRL_BREAK_EVENT
                        try:
                            os.kill(pid, signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
                            p.wait()  # Wait indefinitely
                        except Exception:
                            # Force kill if all else fails
                            p.kill()
                            p.wait()
                else:
                    # If psutil is not available, wait indefinitely for process to exit
                    import time
                    while True:
                        try:
                            # Check if process is still running by sending signal 0
                            os.kill(pid, 0)
                            time.sleep(1)  # Wait 1 second before checking again
                        except OSError:
                            # Process has exited
                            break
            except Exception:
                # Fallback to CTRL_BREAK_EVENT if SIGINT fails
                try:
                    os.kill(pid, signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
                    if HAS_PSUTIL:
                        p = psutil.Process(pid)
                        p.wait()  # Wait indefinitely
                    else:
                        # Wait for process to exit
                        import time
                        while True:
                            try:
                                os.kill(pid, 0)
                                time.sleep(1)
                            except OSError:
                                break
                except Exception:
                    # Force termination as last resort
                    if HAS_PSUTIL:
                        try:
                            p = psutil.Process(pid)
                            p.kill()
                            p.wait()
                        except Exception:
                            pass
        else:
            try:
                # Terminate the entire process group started by setsid
                os.killpg(os.getpgid(pid), signal.SIGINT)
            except Exception:
                os.kill(pid, signal.SIGINT)
            if HAS_PSUTIL:
                try:
                    p = psutil.Process(pid)
                    p.wait()  # Wait indefinitely until process exits
                except Exception:
                    try:
                        p.kill()
                        p.wait()
                    except Exception:
                        pass

        trading_bot_process = None
        _clear_pid()
        return {"status": "success", "message": "Trading bot stopped successfully"}
    except Exception as e:
        return {"status": "error", "message": f"Failed to stop trading bot: {str(e)}"}

@app.get("/start-bot")
def start_bot_get():
    return start_bot()

@app.get("/stop-bot")
def stop_bot_get():
    return stop_bot()

@app.get("/bot-status")
def bot_status():
    global trading_bot_process

    # Check persisted PID first
    pid = _read_pid()
    if pid and _is_process_running(pid):
        return {"status": "running", "pid": pid}

    # Fallback to in-memory handle
    if trading_bot_process and trading_bot_process.poll() is None:
        _write_pid(trading_bot_process.pid)
        return {"status": "running", "pid": trading_bot_process.pid}

    _clear_pid()
    return {"status": "stopped"}