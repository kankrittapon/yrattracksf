from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from hawkcast_bridge import router as hawkcast_router

app = FastAPI(title="Hawkcast YRAT Bridge POC")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Hawkcast-Bridge-Token"],
)
app.include_router(hawkcast_router)

@app.get("/health")
def health():
    return {"ok": True}
