# Indian Stock Research & Market Intelligence Telegram Bot

A Python-based Telegram bot for Indian stock research and daily market summaries. It combines company fundamentals, peer valuation, selected technical indicators, company news, and NIFTY 50 market movers.

> **Disclaimer:** This project is an educational/personal AI testing tool. It is not SEBI-registered research and does not provide personalised financial advice. Market data may be delayed, incomplete, or unavailable.

## Features

### 1. Company Research
- Accepts company names or NSE symbols through Telegram.
- Retrieves key company ratios, strengths, and risks from Screener.in.
- Compares valuation metrics with selected NSE-listed peers using Yahoo Finance.
- Reports P/E, P/B, ROE, peer medians, and valuation premium/discount where data is available.
- Produces a balanced, concise research summary using the Gemini model.

### 2. Technical and Market-Pressure Checks
The bot can answer specific requests involving:
- Estimated buying/selling pressure using up-volume versus down-volume.
- Relative volume against the recent 20-day average.
- 14-day RSI.
- Price relative to the 50-day simple moving average.

These are descriptive indicators, not standalone trading signals.

### 3. Company News
- Retrieves up to five recent headlines available through Yahoo Finance.
- Shows the source and publication date when supplied by the feed.

### 4. Daily Indian Market Briefing
The `market` / `/market` command produces a daily report containing:
- Selected NSE and BSE benchmark indices.
- NIFTY 50 top 20 gainers.
- NIFTY 50 top 20 losers.
- Sector leaders and laggards when data is available.
- A rules-based market mood summary.
- Data limitation notices when a feed is unavailable.

NIFTY 50 movers are derived from the constituent list and daily closing prices. They should not be interpreted as guaranteed real-time intraday rankings.

## Telegram Commands and Usage

Send `/start` or `/help` to display the bot's built-in command guide.

| Command / Message | Purpose |
| --- | --- |
| `/start` | Show welcome message and available commands |
| `/help` | Show command guide |
| `/reset` | Clear the current in-memory chat session |
| `/market` | Generate the daily market briefing |
| `Today's market` | Same as `/market` |
| `Analyze TCS` | Fundamental analysis and peer valuation |
| `Stock Reliance` | Same fundamental research workflow |
| `News Infosys` | Company news only |
| `Technical analysis of HDFCBANK` | Ask for a specific technical/volume analysis |

For best results, use an NSE company name or symbol. The research functions generally use Yahoo Finance tickers with the `.NS` suffix, while the Screener.in function expects the plain symbol.

## How the Project Works

1. Telegram sends an incoming message to the Flask `/webhook` route.
2. The webhook extracts the Telegram chat ID, sender ID, and message text.
3. The sender is checked against the configured `ALLOWED_USERS` allowlist.
4. The request is processed in a background thread.
5. The Gemini model interprets the request and calls the appropriate research tools.
6. The bot formats the response as Telegram-compatible HTML and sends it back to the chat.

The Flask `/` route is a simple health check and returns a status message when the service is running.

## Technology Stack

- Python
- Flask & Gunicorn
- Telegram Bot API
- Google Gemini (`google-genai`)
- Yahoo Finance (`yfinance`)
- Screener.in (HTML parsing with BeautifulSoup)
- NSE / NIFTY Indices public data endpoints
- Requests
- Pandas
- Python `zoneinfo` for India Standard Time

## Project Files

```text
indian-stock-research-bot/
├── stock_bot.py          # Main application
├── requirements.txt      # Python dependencies
├── README.md             # Project documentation
├── .gitignore            # Files that must not be committed
└── .env.example          # Empty configuration template; no real secrets
```

This project is currently a single-file implementation. Update the deployment start command accordingly if you rename the main Python file (for example, `app.py` vs. `stock_bot.py`).

## Configuration and Environment Variables

**Never hardcode credentials or personal Telegram identifiers in the source code.** The application reads its configuration from environment variables.

| Variable | Required | Description |
| --- | --- | --- |
| `GEMINI_API_KEY` | Yes | Google Gemini API key |
| `TELEGRAM_BOT_TOKEN` | Yes | Token issued by Telegram BotFather |
| `ALLOWED_USERS` | Yes | Comma-separated Telegram numeric user IDs allowed to use the bot |

Example configuration format (use placeholders only):

```env
GEMINI_API_KEY=your_gemini_api_key
TELEGRAM_BOT_TOKEN=your_telegram_bot_token
ALLOWED_USERS=111111111,222222222
```

Do not put real values in `README.md`, `.env.example`, screenshots, issue reports, or source control. Configure the real values in the hosting provider's private environment-variable settings.

### Suggested `.gitignore`

```gitignore
.env
.env.*
!.env.example
__pycache__/
*.py[cod]
.venv/
venv/
.idea/
.vscode/
.DS_Store
```

## Local Setup

Use Python 3.10 or newer.

### 1. Clone the Repository

```bash
git clone <your-repository-url>
cd indian-stock-research-bot
```

### 2. Create and Activate a Virtual Environment

Windows PowerShell:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
```

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install Dependencies

Create `requirements.txt` with:

```text
Flask
requests
yfinance
beautifulsoup4
google-genai
pandas
gunicorn
curl_cffi
```

Then run:

```bash
pip install -r requirements.txt
```

### 4. Set Environment Variables

Set `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, and `ALLOWED_USERS` in your local environment (or add a `.env` loader if desired). The current source code does not load a `.env` file automatically.

### 5. Start the Application

For local development:

```bash
flask --app stock_bot run --host=0.0.0.0 --port=5000
```

For a production-style WSGI server:

```bash
gunicorn stock_bot:app
```

Replace `stock_bot` with the Python filename without `.py` if you use a different filename.

- **Health-check route:** `GET /`
- **Telegram update route:** `POST /webhook`

## Deployment on Render

1. Push the project to a GitHub repository.
2. In Render, create a **Web Service** and connect the repository (use a **US region** such as Oregon or Ohio for Gemini API compatibility).
3. Select the Python runtime.
4. Set the **Build Command**:
   ```bash
   pip install -r requirements.txt
   ```
5. Set the **Start Command** (if the file is named `stock_bot.py`):
   ```bash
   gunicorn stock_bot:app
   ```
6. Add the three environment variables in Render's **Environment** settings:
   - `GEMINI_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `ALLOWED_USERS`
7. Deploy the service and confirm that its root URL returns the health-check message.
8. Configure the Telegram bot webhook to point to the deployed service's `/webhook` route. Keep the bot token private while configuring it.

**Important:** This project does not include an automated webhook-registration routine. Configure the webhook separately using Telegram's official Bot API.

## Privacy and Security Notes

All credentials (`GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`) and access-control lists (`ALLOWED_USERS`) are loaded strictly from environment variables.

### Recommended Hardening for Production
The current `/webhook` route checks whether the sender ID is in `ALLOWED_USERS`, but it does **not** validate a Telegram webhook secret header. For public or production deployments, consider adding:
- A Telegram webhook secret token stored as a private environment variable.
- Validation of Telegram's `X-Telegram-Bot-Api-Secret-Token` request header before processing any update.
- Rejection of requests with a missing or incorrect secret.
- Rate limiting and request logging that avoids recording credentials or unnecessary personal data.

### If a Secret Is Ever Exposed
1. Revoke or rotate the exposed credential immediately (regenerate the Telegram bot token via BotFather or rotate the Gemini API key).
2. Update the hosting provider's environment variables.
3. Remove the secret from the repository and clean Git history if it was committed.
4. Review recent usage and logs for unexpected activity.

## Data Sources and Limitations

- **Screener.in:** The application parses public company pages. Page structure or access restrictions may change.
- **Yahoo Finance:** Used for company metrics, price history, index fallback data, and news. Availability, field coverage, and timing are not guaranteed.
- **NSE / NIFTY Indices:** Public website endpoints and constituent CSV locations may change, be rate-limited, or block cloud-hosted requests.
- **BSE:** The application attempts a best-effort parse of public market pages; page markup can change.
- **Gemini:** Generated explanations depend on the model and the data returned by the tools. Users should verify important information independently.

The market report discloses data limitations rather than silently treating missing data as zero or as a complete market picture.

## Troubleshooting

| Symptom | Things to Check |
| --- | --- |
| Service does not start | Confirm Python version, dependencies, start command, and Render logs |
| Missing API key / Gemini errors | Confirm `GEMINI_API_KEY` is set correctly and Render is in a supported region |
| Telegram messages are not answered | Check bot token, webhook configuration, service availability, and `ALLOWED_USERS` |
| Bot says it is a private test bot | Confirm the sender's numeric Telegram ID is included in `ALLOWED_USERS` |
| Market data unavailable | Check provider availability, rate limits, and application logs |
| NIFTY 50 movers are incomplete | Check constituent CSV access and Yahoo Finance daily price availability |
| Company ratios are missing | Check the symbol and whether Screener.in has the expected company page |
| News is empty | Check whether Yahoo Finance has returned news for that ticker |

## Operational Notes

- Chat sessions are stored in the process-local `sessions` dictionary. They are in memory and reset when the service restarts.
- Incoming messages are processed in a background thread. For larger-scale usage, consider a managed task queue and persistent session storage.
- Access control is enforced through `ALLOWED_USERS`.
- Users who self-host this project are responsible for complying with the Terms of Service of Screener.in, NSE, BSE, and Yahoo Finance.

## Disclaimer

This bot is an independent educational and informational software project. It provides automated analysis of publicly available financial and market data for informational purposes only.

It is not a SEBI-registered Investment Adviser or Research Analyst and does not provide personalised investment advice, investment recommendations, or guaranteed returns.

All analytical outputs, valuations, indicators, and AI-generated opinions may contain inaccuracies or outdated information. Users should independently verify all information and consult a SEBI-registered professional before making investment decisions.

The developer accepts no responsibility for financial losses arising from the use or interpretation of this software..
