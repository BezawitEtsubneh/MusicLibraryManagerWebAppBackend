# main.py
from fastapi import FastAPI, Form, File, UploadFile, HTTPException, Depends, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Column, Integer, String, Boolean, create_engine, desc
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from jose import jwt, JWTError
from datetime import datetime, timedelta, timezone
import os, shutil, hashlib
from google.cloud import aiplatform 
from google.auth.exceptions import DefaultCredentialsError 
from dotenv import load_dotenv # --- New imports for OpenAI / dotenv --- from dotenv import load_dotenv import google.generativeai as genai
import google.generativeai as genai

# Example usage:
# response = genai.Completion.create(
#     model="models/text-bison-001",
#     prompt="Hello world!"
# )
# print(response)

# ---------- CONFIG ----------
from database import Base, engine
Base.metadata.create_all(bind=engine)

load_dotenv()  # loads .env
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
SECRET_KEY = os.getenv("SECRET_KEY", "yoursecret")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 1 week
UPLOAD_DIR = "static"
os.makedirs(UPLOAD_DIR, exist_ok=True)

import json
import google.generativeai as gemini

# Load API key from gemini-key.json
GCP_PROJECT_ID = os.getenv("GCP_PROJECT_ID", "tactile-timer-477518-v3")
GCP_LOCATION = os.getenv("GCP_LOCATION", "us-central1")
SERVICE_ACCOUNT_JSON = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "gemini-service-account.json")

aiplatform.init(
    project=GCP_PROJECT_ID,
    location=GCP_LOCATION,
    credentials=SERVICE_ACCOUNT_JSON  # path to your service account JSON
)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
# ---------- DATABASE ----------
DATABASE_URL = "sqlite:///./app.db"
Base = declarative_base()
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

# ---------- MODELS ----------
class User(Base):
    __tablename__ = "User"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    email = Column(String, unique=True, index=True, nullable=True)
    full_name = Column(String, nullable=True)
    hashed_password = Column(String, nullable=False)
    disabled = Column(Boolean, default=False)

class Album(Base):
    __tablename__ = "Album"
    Album_id = Column(Integer, primary_key=True, index=True)
    Album_title = Column(String, index=True)
    Total_tracks = Column(Integer)
    youtube_url = Column(String, nullable=True)

class Song(Base):
    __tablename__ = "Song"
    Songs_id = Column(Integer, primary_key=True, index=True)
    Songs_name = Column(String, index=True)
    Gener = Column(String)
    youtube_url = Column(String, nullable=True)

class Artist(Base):
    __tablename__ = "Artist"
    Artist_id = Column(Integer, primary_key=True, index=True)
    Artist_name = Column(String, nullable=False)
    Country = Column(String, nullable=False)
    youtube_url = Column(String, nullable=True)

class ChatInput(BaseModel):
    user_message: str
    library_context: Optional[Dict[str, Any]] = None
    history: Optional[List[Dict[str, str]]] = None
Base.metadata.create_all(bind=engine)

# ---------- SCHEMAS ----------
class UserSchema(BaseModel):
    username: str
    email: Optional[str] = None
    full_name: Optional[str] = None
    disabled: Optional[bool] = None

class UserInDB(UserSchema):
    hashed_password: str

class Token(BaseModel):
    access_token: str
    token_type: str

# ---------- APP ----------
app = FastAPI()
GCP_PROJECT_ID = os.getenv("GCP_PROJECT_ID")
GCP_LOCATION = os.getenv("GCP_LOCATION", "us-central1")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://music-library-web-app-frontend-5xq9.vercel.app"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

# ---------- UTILS ----------
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_password_hash(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return get_password_hash(plain_password) == hashed_password

def get_user(db: Session, username: str) -> Optional[UserInDB]:
    user = db.query(User).filter(User.username == username).first()
    if user:
        user_data = {k: v for k, v in user.__dict__.items() if k in UserInDB.__fields__ and k != "hashed_password"}
        return UserInDB(**user_data, hashed_password=user.hashed_password)
    return None

def authenticate_user(db: Session, username: str, password: str) -> Optional[UserInDB]:
    user_obj = db.query(User).filter(User.username == username).first()
    if not user_obj:
        return None
    if not verify_password(password, user_obj.hashed_password):
        return None
    user_data = {k: v for k, v in user_obj.__dict__.items() if k in UserInDB.__fields__ and k != "hashed_password"}
    return UserInDB(**user_data, hashed_password=user_obj.hashed_password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

# ---------- AUTH ----------
async def get_current_user(access_token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    if not access_token:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        payload = jwt.decode(access_token, SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")
        if username is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
    except JWTError:
        raise HTTPException(status_code=401, detail="Unauthorized")
    user = get_user(db, username)
    if user is None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return user

async def get_current_active_user(current_user: UserInDB = Depends(get_current_user)):
    if current_user.disabled:
        raise HTTPException(status_code=400, detail="Inactive user")
    return current_user

# ---------- ROOT ----------
@app.api_route("/", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
async def root():
    return {"message": "Backend is running!"}

# ---------- AUTH ENDPOINTS ----------
@app.post("/signup", response_model=UserSchema)
def signup(username: str = Form(...), email: str = Form(...), password: str = Form(...),
           full_name: Optional[str] = Form(None), db: Session = Depends(get_db)):
    if db.query(User).filter((User.username == username) | (User.email == email)).first():
        raise HTTPException(status_code=400, detail="Username or email already registered")
    hashed_password = get_password_hash(password)
    new_user = User(username=username, email=email, full_name=full_name, hashed_password=hashed_password)
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return new_user

@app.post("/token")
def login_for_access_token(response: Response, form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    try:
        user = authenticate_user(db, form_data.username, form_data.password)
        if not user:
            raise HTTPException(status_code=401, detail="Incorrect username or password")

        access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
        access_token = create_access_token(data={"sub": user.username}, expires_delta=access_token_expires)
        response.set_cookie(
            key="access_token",
            value=access_token,
            httponly=True,
            secure=False,
            samesite="lax",
            expires=int(access_token_expires.total_seconds())
        )
        return {"access_token": access_token, "token_type": "bearer"}
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/logout")
def logout(response: Response):
    response.delete_cookie("access_token")
    return {"message": "Logged out successfully"}

@app.get("/users/me/", response_model=UserSchema)
async def read_users_me(current_user: UserInDB = Depends(get_current_active_user)):
    return current_user

# ---------- DASHBOARD ----------
@app.get("/api/dashboard")
async def get_dashboard(db: Session = Depends(get_db)):
    total_songs = db.query(Song).count()
    total_albums = db.query(Album).count()
    total_artists = db.query(Artist).count()
    return {"totals": {"songs": total_songs, "albums": total_albums, "artists": total_artists}}

# ---------- ALBUMS (YouTube version) ----------
@app.get("/api/albums/all")
async def get_all_albums(db: Session = Depends(get_db)):
    albums = db.query(Album).all()
    return [{"Album_id": a.Album_id, "Album_title": a.Album_title,
             "Total_tracks": a.Total_tracks, "youtube_url": a.youtube_url} for a in albums]

@app.post("/api/albums/create")
async def create_album(Album_title: str = Form(...), Total_tracks: int = Form(...),
                       youtube_url: str = Form(None), db: Session = Depends(get_db)):
    album = Album(Album_title=Album_title, Total_tracks=Total_tracks, youtube_url=youtube_url)
    db.add(album)
    db.commit()
    db.refresh(album)
    return {"Album_id": album.Album_id, "Album_title": album.Album_title,
            "Total_tracks": album.Total_tracks, "youtube_url": album.youtube_url}

@app.put("/api/albums/{album_id}")
async def update_album(album_id: int, Album_title: str = Form(...), Total_tracks: int = Form(...),
                       youtube_url: str = Form(None), db: Session = Depends(get_db)):
    album = db.query(Album).filter(Album.Album_id == album_id).first()
    if not album:
        raise HTTPException(status_code=404, detail="Album not found")
    album.Album_title = Album_title
    album.Total_tracks = Total_tracks
    album.youtube_url = youtube_url
    db.commit()
    db.refresh(album)
    return {"Album_id": album.Album_id, "Album_title": album.Album_title,
            "Total_tracks": album.Total_tracks, "youtube_url": album.youtube_url}

@app.delete("/api/albums/{album_id}")
async def delete_album(album_id: int, db: Session = Depends(get_db)):
    album = db.query(Album).filter(Album.Album_id == album_id).first()
    if not album:
        raise HTTPException(status_code=404, detail="Album not found")
    db.delete(album)
    db.commit()
    return {"message": "Album deleted successfully"}

# ---------- SONGS (YouTube version) ----------
@app.get("/api/songs/all")
async def get_all_songs(db: Session = Depends(get_db)):
    songs = db.query(Song).all()
    return [{"Songs_id": s.Songs_id, "Songs_name": s.Songs_name,
             "Gener": s.Gener, "youtube_url": s.youtube_url} for s in songs]

@app.post("/api/songs/create")
async def create_song(Songs_name: str = Form(...), Gener: str = Form(...),
                      youtube_url: str = Form(None), db: Session = Depends(get_db)):
    song = Song(Songs_name=Songs_name, Gener=Gener, youtube_url=youtube_url)
    db.add(song)
    db.commit()
    db.refresh(song)
    return {"Songs_id": song.Songs_id, "Songs_name": song.Songs_name,
            "Gener": song.Gener, "youtube_url": song.youtube_url}

@app.put("/api/songs/{song_id}")
async def update_song(song_id: int, Songs_name: str = Form(...), Gener: str = Form(...),
                      youtube_url: str = Form(None), db: Session = Depends(get_db)):
    song = db.query(Song).filter(Song.Songs_id == song_id).first()
    if not song:
        raise HTTPException(status_code=404, detail="Song not found")
    song.Songs_name = Songs_name
    song.Gener = Gener
    song.youtube_url = youtube_url
    db.commit()
    db.refresh(song)
    return {"Songs_id": song.Songs_id, "Songs_name": song.Songs_name,
            "Gener": song.Gener, "youtube_url": song.youtube_url}

@app.delete("/api/songs/{song_id}")
async def delete_song(song_id: int, db: Session = Depends(get_db)):
    song = db.query(Song).filter(Song.Songs_id == song_id).first()
    if not song:
        raise HTTPException(status_code=404, detail="Song not found")
    db.delete(song)
    db.commit()
    return {"message": "Song deleted successfully"}

# ---------- ARTISTS (YouTube version) ----------
@app.get("/api/artists/all")
async def get_all_artists(db: Session = Depends(get_db)):
    artists = db.query(Artist).all()
    return [{"Artist_id": a.Artist_id, "Artist_name": a.Artist_name,
             "Country": a.Country, "youtube_url": a.youtube_url} for a in artists]

@app.post("/api/artists/create")
async def create_artist(Artist_name: str = Form(...), Country: str = Form(...),
                        youtube_url: str = Form(None), db: Session = Depends(get_db)):
    artist = Artist(Artist_name=Artist_name, Country=Country, youtube_url=youtube_url)
    db.add(artist)
    db.commit()
    db.refresh(artist)
    return {"Artist_id": artist.Artist_id, "Artist_name": artist.Artist_name,
            "Country": artist.Country, "youtube_url": artist.youtube_url}

@app.put("/api/artists/{artist_id}")
async def update_artist(artist_id: int, Artist_name: str = Form(...), Country: str = Form(...),
                        youtube_url: str = Form(None), db: Session = Depends(get_db)):
    artist = db.query(Artist).filter(Artist.Artist_id == artist_id).first()
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    artist.Artist_name = Artist_name
    artist.Country = Country
    artist.youtube_url = youtube_url
    db.commit()
    db.refresh(artist)
    return {"Artist_id": artist.Artist_id, "Artist_name": artist.Artist_name,
            "Country": artist.Country, "youtube_url": artist.youtube_url}

@app.delete("/api/artists/{artist_id}")
async def delete_artist(artist_id: int, db: Session = Depends(get_db)):
    artist = db.query(Artist).filter(Artist.Artist_id == artist_id).first()
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    db.delete(artist)
    db.commit()
    return {"message": "Artist deleted successfully"}

# ---------- AI CHATBOT ----------
@app.post("/api/chat")
async def chat_with_gemini(chat: ChatInput):
    try:
        system_prompt = (
            "You are MusicMate, a helpful assistant for a music library. "
            "Give concise and structured answers."
        )

        # Build conversation messages
        messages = [{"role": "system", "content": system_prompt}]

        # Add library context
        if chat.library_context:
            context_parts = [
                f"{k}: {', '.join(map(str, v[:10])) if isinstance(v, (list, tuple)) else v}"
                for k, v in chat.library_context.items()
            ]
            messages.append({"role": "user", "content": "User library summary: " + " | ".join(context_parts)})

        # Add previous conversation history
        if chat.history:
            for h in chat.history:
                role = h.get("role", "user")
                content = h.get("content", "")
                messages.append({"role": role, "content": content})

        # Add current user message
        messages.append({"role": "user", "content": chat.user_message})

        # Call Gemini chat model using AI Platform SDK
        response = aiplatform.chat_model.ChatModel.from_pretrained(GEMINI_MODEL).predict(
            messages=messages,
            temperature=0.7,
            max_output_tokens=500
        )

        bot_response = response.text  # AI Platform response

        return {"bot_response": bot_response}

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Gemini error: {str(e)}")
app.mount("/static", StaticFiles(directory="static"), name="static")
