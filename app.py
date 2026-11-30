from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI(title='Студия шильдов — демо')
app.mount('/assets', StaticFiles(directory=Path(__file__).with_name('assets')), name='assets')

@app.get('/')
def index():
    return FileResponse(Path(__file__).with_name('neoterm.html'))
