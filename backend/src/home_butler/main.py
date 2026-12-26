import uvicorn

from home_butler.api.app import create_app

# The web app with the Telegram bot, and `home-butler` (pyproject scripts) to run it here

app = create_app(with_bot=True)


def run():
    # No uvicorn access log: it prints whole URLs, and a store's login callback carries a
    # one-time code and state in its query. Requests are logged by path in api/app.py.
    uvicorn.run("home_butler.main:app", host="127.0.0.1", port=8000, reload=False, access_log=False)


if __name__ == "__main__":
    run()
