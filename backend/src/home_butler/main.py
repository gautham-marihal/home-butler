import uvicorn

from home_butler.api.app import create_app

# The web app with the Telegram bot, and `home-butler` (pyproject scripts) to run it here

app = create_app(with_bot=True)


def run():
    uvicorn.run("home_butler.main:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    run()
