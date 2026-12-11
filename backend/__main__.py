import uvicorn
import config

if __name__ == "__main__":
    uvicorn.run("backend.app:app", host=config.WEB_HOST, port=config.WEB_PORT)
