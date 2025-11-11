# CryptoAI Trading Dashboard

A real-time cryptocurrency trading dashboard with an autonomous trading bot.

## Features

- Real-time portfolio balance tracking
- Autonomous trading bot with multiple strategies
- Beautiful dark theme UI with yellow accents
- Run/Stop controls for the trading bot
- Live price updates and asset breakdown

## Setup Instructions

### Prerequisites

- Python 3.8+
- Node.js 16+
- npm or yarn

### Backend Setup

1. Navigate to the backend directory:
   ```bash
   cd backend
   ```

2. Create a virtual environment:
   ```bash
   python -m venv venv
   ```

3. Activate the virtual environment:
   - Windows: `venv\Scripts\activate`
   - macOS/Linux: `source venv/bin/activate`

4. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

5. Create a `config.py` file with your API credentials:
   ```python
   ROOSTOO_API_KEY = "your_api_key_here"
   ROOSTOO_API_SECRET = "your_api_secret_here"
   ```

6. Start the backend server:
   ```bash
   python run_server.py
   ```

The backend will be available at `http://localhost:8000`

### Frontend Setup

1. Install dependencies (from the `frontend/` directory):
   ```bash
   npm install
   ```

2. Start the development server:
   ```bash
   npm run dev
   ```

The frontend will be available at `http://localhost:3000`

### Live Portfolio Chart

The dashboard includes a real-time portfolio value chart fed by a WebSocket stream.

- Backend WebSocket: `ws://localhost:8000/ws/portfolio`
- Frontend component: `components/portfolio-chart.tsx`

Optional configuration:

- Set `NEXT_PUBLIC_WS_BASE` to override the WebSocket base URL, e.g. `ws://127.0.0.1:8000`.

## Usage

1. **Start the Backend**: Run the FastAPI server first
2. **Start the Frontend**: Run the Next.js development server
3. **Access the Dashboard**: Open `http://localhost:3000` in your browser
4. **Control the Bot**: Use the Run/Stop buttons in the header to control the trading bot

## Trading Bot Features

- **Multiple Strategies**: Mean reversion, MACD crossover, RSI, Bollinger Bands, and combined strategies
- **Risk Management**: Stop-loss, take-profit, and trailing stop mechanisms
- **Portfolio Management**: Position sizing and risk allocation
- **Real-time Monitoring**: Live updates of portfolio value and trading activities

## API Endpoints

- `GET /balance` - Get current portfolio balance
- `POST /start-bot` - Start the trading bot
- `POST /stop-bot` - Stop the trading bot
- `GET /bot-status` - Get current bot status

## File Structure

```
Crypto-Dashboard/
├── frontend/               # Next.js frontend
│   ├── app/
│   │   ├── page.tsx        # Main dashboard page
│   │   └── ...
│   ├── components/
│   ├── public/
│   └── ...
└── backend/                # Python backend
    ├── api_server.py       # FastAPI server
    ├── run_server.py       # Entry point to run the API server
    ├── new.py              # Trading bot logic
    ├── lib/
    │   └── trading_api.py  # API client
    ├── data/               # Logs and histories
    └── requirements.txt    # Python dependencies
```

## Important Notes

- The trading bot uses real API calls to a mock trading platform
- Always test with small amounts first
- Monitor the bot's performance and adjust parameters as needed
- The bot includes comprehensive logging for debugging

## Troubleshooting

1. **Backend won't start**: Check if port 8000 is available
2. **Frontend can't connect**: Ensure the backend is running on port 8000
3. **Bot won't start**: Check API credentials in `config.py`
4. **Dependencies issues**: Reinstall requirements with `pip install -r requirements.txt`

## License

This project is for educational purposes. Use at your own risk.
