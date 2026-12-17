import uvicorn

from home_butler.api.app import create_app

app = create_app()


def run() -> None:
    uvicorn.run("home_butler.main:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    run()
