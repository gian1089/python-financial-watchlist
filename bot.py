"""
Avvia il bot Telegram della Financial Watchlist.

    python bot.py                 bot sempre attivo (comandi + riepilogo serale)
    python bot.py --invia-report  invia un solo report e termina
"""

from financial_watchlist.telegram_bot import main


if __name__ == "__main__":
    main()
