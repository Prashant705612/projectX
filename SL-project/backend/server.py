from fastapi import FastAPI, APIRouter, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict, EmailStr
from typing import List, Optional, Dict, Any
import uuid
from datetime import datetime, timezone, timedelta
from passlib.context import CryptContext
import jwt
from enum import Enum

# ---------------- ENV ----------------
ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

mongo_url = os.environ["MONGO_URL"]
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ["DB_NAME"]]

SECRET_KEY = os.environ["JWT_SECRET_KEY"]
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()

app = FastAPI()
api_router = APIRouter(prefix="/api")

# ---------------- ENUMS ----------------
class UserRole(str, Enum):
    FRESHER = "fresher"
    SENIOR = "senior"

class ClubDomain(str, Enum):
    TECHNICAL = "Technical"
    CULTURAL = "Cultural"
    SPORTS = "Sports"
    MANAGEMENT = "Management"
    LITERARY = "Literary"
    SOCIAL = "Social"

class RecruitmentStatus(str, Enum):
    OPEN = "Open"
    CLOSED = "Closed"
    UPCOMING = "Upcoming"

# ---------------- MODELS ----------------
class UserSignup(BaseModel):
    name: str
    email: EmailStr
    password: str
    role: UserRole

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class User(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    email: EmailStr
    role: UserRole
    verified: bool = True   # ✅ AUTO VERIFIED
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class UserResponse(BaseModel):
    id: str
    name: str
    email: str
    role: str
    verified: bool

class Token(BaseModel):
    access_token: str
    token_type: str
    user: UserResponse

class ClubResponse(BaseModel):
    id: str
    name: str
    description: str
    domain: str
    skills: List[str]
    time_commitment: str
    recruitment_status: str
    contact: str
    image_url: str
    tags: List[str]
    member_count: int

# ---------------- HELPERS ----------------
def hash_password(password: str):
    return pwd_context.hash(password)

def verify_password(plain, hashed):
    return pwd_context.verify(plain, hashed)

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)):
    token = credentials.credentials
    payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0})
    if not user:
        raise HTTPException(401, "User not found")
    return user

# ---------------- AUTH ----------------
@api_router.post("/auth/signup", response_model=Token)
async def signup(user_data: UserSignup):

    if await db.users.find_one({"email": user_data.email}):
        raise HTTPException(400, "Email already registered")

    user_dict = user_data.model_dump()
    hashed_password = hash_password(user_dict.pop("password"))

    user = User(**user_dict)

    user_doc = user.model_dump()
    user_doc["password"] = hashed_password
    user_doc["created_at"] = user_doc["created_at"].isoformat()

    await db.users.insert_one(user_doc)

    token = create_access_token({"sub": user.id})

    return Token(
        access_token=token,
        token_type="bearer",
        user=UserResponse(**user.model_dump())
    )

@api_router.post("/auth/login", response_model=Token)
async def login(user_data: UserLogin):

    user = await db.users.find_one({"email": user_data.email}, {"_id": 0})

    if not user or not verify_password(user_data.password, user["password"]):
        raise HTTPException(401, "Invalid email or password")

    token = create_access_token({"sub": user["id"]})

    return Token(
        access_token=token,
        token_type="bearer",
        user=UserResponse(
            id=user["id"],
            name=user["name"],
            email=user["email"],
            role=user["role"],
            verified=user["verified"]
        )
    )

@api_router.get("/auth/me", response_model=UserResponse)
async def get_me(current_user: dict = Depends(get_current_user)):
    return current_user

# ---------------- CLUBS ----------------
@api_router.get("/clubs", response_model=List[ClubResponse])
async def get_clubs(domain: Optional[str] = None):
    query = {} if not domain else {"domain": domain}
    return await db.clubs.find(query, {"_id": 0}).to_list(100)

# ---------------- APP SETUP ----------------
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("shutdown")
async def shutdown_db():
    client.close()