import os

from fastapi import FastAPI

app = FastAPI()
database_url = os.getenv("DATABASE_URL")
api_token = os.environ.get("API_TOKEN")
