import json
import pathlib
from flask import Flask, request, redirect, send_file, send_from_directory, session, render_template_string
import os, json, io, urllib.parse, shutil, time, subprocess, threading, tempfile, glob
from pathlib import Path
from PIL import Image, ImageOps, ImageEnhance, ImageFilter

app = Flask(__name__)
app.secret_key = "studio-secret"
BASE = Path("photos")
BASE.mkdir(exist_ok=True)
(BASE / "Default").mkdir(exist_ok=True)
(BASE / "Edited").mkdir(exist_ok=True)

# === WIRELESS + WIRED WATCH FOLDERS ===
# Wireless: SnapBridge
# Wired: USB OTG / Cable, dito pumapasok pag naka-kabit camera sa phone
BASE_WATCH = [
    Path("/sdcard/DCIM/Nikon/SnapBridge"),  # Wireless SnapBridge
    Path("/sdcard/DCIM/Z5"),
    Path("/sdcard/Pictures/Z5"),
    Path("/sdcard/DCIM/Nikon/Z5"),
    Path("/sdcard/Albums/Z5"),  # Wired copy dito madalas
    Path("/sdcard/Z5"),
    Path("/sdcard/DCIM/100NZ5"),  # Wired, Nikon folder name
    Path("/sdcard/DCIM/101NZ5"),
    Path("/sdcard/DCIM"),  # Wired minsan dito diretso
]

def get_watch_folders():
    # Dynamic scan para sa Wired USB OTG
    folders = list(BASE_WATCH)
    # USB OTG storage, hal. /storage/1234-ABCD/DCIM/100NZ5
    for pattern in ["/storage/*/DCIM/*", "/storage/*/DCIM", "/mnt/media_rw/*/DCIM/*", "/storage/emulated/0/DCIM/Nikon/SnapBridge"]:
        for p in glob.glob(pattern):
            pp = Path(p)
            if pp.is_dir() and pp not in folders:
                folders.append(pp)
    # Gawa ng base folders kung wala pa
    for p in BASE_WATCH:
        try:
            p.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
    return folders

def wired_status():
    import time as _t, os as _o
    _p=_o.path.join(_o.path.dirname(_o.path.abspath(__file__)),"ptp.log")
    try:
        if _t.time()-_o.path.getmtime(_p)<15: return "WIRED: Connected (PTP tether)"
    except Exception: pass
    # Check kung may wired USB camera folder na may laman
    wired_paths = []
    for pattern in ["/storage/*/DCIM/*", "/mnt/media_rw/*/DCIM/*"]:
        for p in glob.glob(pattern):
            if "emulated" not in p:
                wired_paths.append(p)
    if wired_paths:
        return f"🔌 WIRED: Connected ({len(wired_paths)} folders)"
    return "🔌 WIRED: Ready - ikabit mo USB OTG cable"

WATCH_FOLDER = BASE_WATCH[0]
MAP_FILE = BASE / "_watch_map.json"
UPLOADED_FILE = BASE / "_drive_uploaded.json"
ACTIVE_FILE = BASE / "_active_folder.txt"

DRIVE_REMOTE = "drive"
DRIVE_BASE = "VMP-Studio"
AUTO_UPLOAD = True
AUTO_DELETE_AFTER_UPLOAD = True
PREVIEW_MAX = 1200
AUTO_REFRESH_SECS = 20
ONLINE_GUEST_URL = "https://dvjvboi.github.io/foto-studio/"  # 20 secs na, dati 15

def get_active_persistent():
    try:
        if ACTIVE_FILE.exists():
            v = ACTIVE_FILE.read_text().strip()
            if v:
                return v
    except Exception:
        pass
    return "Z5"
def set_active_persistent(name):
    try:
        ACTIVE_FILE.write_text(name)
    except Exception:
        pass
    session["active"] = name

def load_uploaded():
    try:
        if UPLOADED_FILE.exists():
            return set(json.loads(UPLOADED_FILE.read_text()))
    except Exception:
        pass
    return set()
def save_uploaded(s):
    try:
        UPLOADED_FILE.write_text(json.dumps(list(s)))
    except Exception:
        pass

def make_preview(src_path, folder, fname):
    try:
        dest_dir = BASE / folder
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / fname
        if dest.exists():
            return dest
        im = ImageOps.exif_transpose(Image.open(src_path)).convert("RGB")
        w, h = im.size
        if max(w, h) > PREVIEW_MAX:
            scale = PREVIEW_MAX / max(w, h)
            im = im.resize((int(w*scale), int(h*scale)), Image.LANCZOS)
        im.save(dest, "JPEG", quality=85, optimize=True)
        print(f"PREVIEW: Saved {dest} {dest.stat().st_size//1024}KB", flush=True)
        return dest
    except Exception as e:
        print(f"PREVIEW fail: {e}", flush=True)
        return None

def drive_upload_one(local_path, drive_folder):
    try:
        dest = f"{DRIVE_REMOTE}:{DRIVE_BASE}/{drive_folder}/"
        res = subprocess.run(["rclone", "copy", str(local_path), dest], capture_output=True, text=True, timeout=180)
        return res.returncode == 0
    except Exception:
        return False

def drive_download_full(folder, fname):
    try:
        tmp = Path(tempfile.gettempdir()) / f"full_{fname}"
        src = f"{DRIVE_REMOTE}:{DRIVE_BASE}/{folder}/{fname}"
        res = subprocess.run(["rclone", "copyto", src, str(tmp)], capture_output=True, text=True, timeout=180)
        if res.returncode == 0 and tmp.exists():
            return tmp
        return None
    except Exception:
        return None

def drive_upload_async(file_list, drive_folder):
    def run():
        for local_path in file_list:
            drive_upload_one(local_path, drive_folder)
    threading.Thread(target=run, daemon=True).start()

def load_map():
    try:
        if MAP_FILE.exists():
            return json.loads(MAP_FILE.read_text())
    except Exception:
        pass
    return {}
def save_map(m):
    try:
        MAP_FILE.write_text(json.dumps(m))
    except Exception:
        pass

def is_ready_file(path):
    try:
        s1 = path.stat().st_size
        if s1 == 0 or s1 < 20000:
            return False
        if time.time()-path.stat().st_mtime>5:
            return True
        time.sleep(0.5)
        if s1 != path.stat().st_size:
            return False
        return True
    except Exception:
        return False

def is_nikon_pic(path):
    name = path.name.upper()
    if name.startswith("IMG_") or name.startswith("PXL_") or name.startswith("SCREENSHOT") or name.startswith("VID_") or name.startswith("PANORAMA") or name.startswith("FB_") or name.startswith("WHATSAPP"):
        return False
    if name.startswith("DSC_") or name.startswith("DSCN") or name.startswith("_DSC") or name.startswith("_VMP") or name.startswith("VMP") or name.startswith("Z5_"):
        return True
    try:
        im = Image.open(path)
        exif = im.getexif()
        if exif:
            make = str(exif.get(271, "")).upper()
            model = str(exif.get(272, "")).upper()
            if "NIKON" in make or "NIKON" in model or "Z 5" in model:
                return True
            if make != "" and "NIKON" not in make:
                return False
    except Exception:
        pass
    return False

def find_file_location(fname):
    for wf in get_watch_folders():
        if (wf / fname).exists():
            return wf
    for d in BASE.iterdir():
        if d.is_dir() and (d / fname).exists():
            return d
    return WATCH_FOLDER

def folders():
    fs = sorted([d.name for d in BASE.iterdir() if d.is_dir() and not d.name.startswith("_")])
    if "Z5" not in fs:
        fs.append("Z5")
    if "Edited" not in fs:
        fs.append("Edited")
    return sorted(fs) or ["Default"]

def active_folder():
    try:
        v = session.get("active")
        if v:
            return v
    except Exception:
        pass
    return get_active_persistent()

def file_path(folder, fname):
    for wf in get_watch_folders():
        if (wf / fname).exists():
            return wf
    if (BASE / folder / fname).exists():
        return BASE / folder
    m = load_map()
    if m.get(fname) == folder:
        loc = find_file_location(fname)
        if (loc / fname).exists():
            return loc
    return BASE / folder

def files_in(f, assign_active=None):
    if assign_active is None:
        try:
            assign_active = active_folder()
        except Exception:
            assign_active = get_active_persistent()
    own = []
    if f != "Z5":
        p = BASE / f
        p.mkdir(parents=True, exist_ok=True)
        own = [x.name for x in p.iterdir() if x.is_file() and x.suffix.lower() in (".jpg",".jpeg",".png",".webp")]
    if f == "Z5":
        p = BASE / "Z5"
        if p.exists():
            own += [x.name for x in p.iterdir() if x.is_file() and x.suffix.lower() in (".jpg",".jpeg",".png",".webp")]
    m = load_map()
    changed = False
    for wf in get_watch_folders():
        if not wf.exists():
            continue
        try:
            for x in wf.iterdir():
                if x.is_file() and x.suffix.lower() in (".jpg",".jpeg",".png",".webp"):
                    if not is_nikon_pic(x):
                        continue
                    if not is_ready_file(x):
                        continue
                    if x.name not in m:
                        m[x.name] = assign_active
                        changed = True
        except Exception:
            continue
    if changed:
        save_map(m)
    assigned = []
    for name, folder in m.items():
        if folder != f:
            continue
        loc = find_file_location(name)
        if (loc / name).exists() and is_ready_file(loc / name):
            assigned.append(name)
    if f == "Z5":
        for wf in get_watch_folders():
            if not wf.exists():
                continue
            try:
                for x in wf.iterdir():
                    if x.is_file() and x.suffix.lower() in (".jpg",".jpeg",".png",".webp") and x.name not in m and is_nikon_pic(x) and is_ready_file(x):
                        assigned.append(x.name)
            except Exception:
                continue
    return sorted(set(own + assigned), key=lambda n: ((find_file_location(n)/n).stat().st_mtime if (find_file_location(n)/n).exists() else 0, n), reverse=True)

def edited_name(fname, preset_name=""):
    stem = Path(fname).stem
    suffix = Path(fname).suffix
    if "_EDITED" in stem.upper():
        base = stem
    else:
        base = stem + "_EDITED"
        if preset_name:
            base = stem + "_" + preset_name.upper()
    candidate = base + suffix
    i = 2
    while (BASE / "Edited" / candidate).exists():
        candidate = f"{base}{i}{suffix}"
        i += 1
    return candidate

def auto_upload_loop():
    print("AUTO DRIVE + WIRED: Started - every 10 sec", flush=True)
    while True:
        try:
            if AUTO_UPLOAD:
                m = load_map()
                uploaded = load_uploaded()
                for mk in BASE.glob('*/.pending_*'):
                    pf = mk.parent / mk.name[9:]; pkey = f'{mk.parent.name}/{pf.name}'
                    if pf.exists() and pkey not in uploaded and drive_upload_one(pf, mk.parent.name):
                        uploaded.add(pkey); save_uploaded(uploaded); mk.unlink(missing_ok=True); print(f'RETRY UPLOADED: {pkey}')
                for wf in get_watch_folders():
                    if not wf.exists():
                        continue
                    # Wag i-delete yung nasa wired USB camera mismo, copy lang
                    is_wired_usb = "/storage/" in str(wf) and "emulated" not in str(wf) or "/mnt/media_rw" in str(wf)
                    try:
                        for x in wf.iterdir():
                            if not x.is_file():
                                continue
                            if x.suffix.lower() not in (".jpg",".jpeg",".png",".webp"):
                                continue
                            if not is_nikon_pic(x):
                                continue
                            if not is_ready_file(x):
                                continue
                            folder = m.get(x.name, get_active_persistent())
                            if x.name not in m:
                                m[x.name] = folder
                                save_map(m)
                            key = f"{folder}/{x.name}"
                            if key in uploaded:
                                continue
                            print(f"AUTO: Found {key} sa {wf} {'WIRED' if is_wired_usb else 'WIRELESS'}, uploading...", flush=True)
                            make_preview(x, folder, x.name); auto_edit_new(x, folder, x.name)
                            prev = BASE / folder / x.name
                            if not is_wired_usb and prev.exists() and prev.stat().st_size>0:
                                x.unlink(missing_ok=True); print(f'DELETED ORIGINAL, preview kept: {x.name}')
                            ok_up = drive_upload_one(prev, folder)
                            if not ok_up:
                                (BASE/folder/('.pending_'+x.name)).write_text('1')
                            if ok_up:
                                uploaded.add(key)
                                save_uploaded(uploaded)
                                print(f"AUTO: OK {key}", flush=True)
                                if AUTO_DELETE_AFTER_UPLOAD and not is_wired_usb:
                                    # Wireless lang buburahin sa phone, wired sa camera SD hindi gagalawin
                                    try:
                                        x.unlink(missing_ok=True)
                                        print(f"AUTO DELETE: {key} preview kept", flush=True)
                                    except Exception:
                                        pass
                    except Exception as e:
                        continue
        except Exception as e:
            print(f"AUTO error: {e}", flush=True)
        time.sleep(1)

if AUTO_UPLOAD:
    threading.Thread(target=auto_upload_loop, daemon=True).start()

HTML = """<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'><style>
*{box-sizing:border-box} body{margin:0;font-family:sans-serif;background:#111;color:#fff}
.top{padding:12px 14px;position:sticky;top:0;background:#111;z-index:5;border-bottom:1px solid #222}
.folders{display:flex;gap:6px;overflow-x:auto;padding:8px 0}
.fbtn{padding:6px 12px;border-radius:20px;border:1px solid #333;background:#1c1c1c;color:#ccc;font-size:12px;white-space:nowrap;text-decoration:none}
.fbtn.on{background:#fff;color:#111;font-weight:700}
.live{background:#ffcc00;color:#000;font-size:11px;padding:4px 8px;border-radius:20px;font-weight:700}
.drive{background:#4285F4;color:#fff;font-size:11px;padding:4px 8px;border-radius:20px;font-weight:700}
.auto{background:#00c853;color:#000;font-size:11px;padding:4px 8px;border-radius:20px;font-weight:700}
.edited{background:#ff9800;color:#000;font-size:11px;padding:4px 8px;border-radius:20px;font-weight:700}
.wired{background:#9c27b0;color:#fff;font-size:11px;padding:4px 8px;border-radius:20px;font-weight:700}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;padding:8px}
.thumbwrap{position:relative;border-radius:8px;overflow:hidden;background:#222}
.thumb{width:100%;aspect-ratio:3/4;object-fit:cover;display:block;cursor:pointer}
.chk{position:absolute;top:6px;left:6px;width:22px;height:22px;accent-color:#ffcc00;z-index:2;cursor:pointer}
.thumbwrap.selected{outline:3px solid #ffcc00}
.bar2{position:sticky;top:0;background:#1c1c1c;padding:8px;border-radius:8px;margin:8px;display:none;gap:6px;flex-wrap:wrap;align-items:center}
.bar2.show{display:flex}
.modal{display:none;position:fixed;inset:0;background:rgba(0,0,0,.96);z-index:99;flex-direction:column;align-items:center;justify-content:flex-start;padding:10px;overflow-y:auto}
.modal.show{display:flex}
.big{max-width:100%;max-height:58vh;object-fit:contain;border-radius:10px}
.btn{padding:8px 14px;border-radius:8px;border:0;background:#fff;color:#111;font-size:13px;margin:4px;text-decoration:none;display:inline-block;cursor:pointer}
.btn2{background:#222;color:#fff;border:1px solid #333}
.btn-drive{background:#4285F4;color:#fff}
.btn-danger{background:#ff3333;color:#fff}
.btn-on{background:#00c853;color:#000;font-weight:700}
.btn-off{background:#333;color:#fff}
.bar{display:flex;gap:8px;align-items:center;justify-content:center;margin:10px 0}
.qrbox{background:#fff;padding:8px;border-radius:10px;text-align:center}
.qrbox img{width:110px;height:110px;display:block}
.qrbox span{color:#111;font-size:10px}
.qrFolderModal{display:none;position:fixed;inset:0;background:rgba(0,0,0,.9);z-index:200;align-items:center;justify-content:center;flex-direction:column}
.qrFolderModal.show{display:flex}
.count{opacity:.6;font-size:12px}
input,select{padding:8px;border-radius:8px;border:1px solid #333;background:#1c1c1c;color:#fff}
</style></head><body>
<div class='top'>
<div style='font-weight:700;font-size:16px'>📸 MY FOTO STUDIO <span style='opacity:.5;font-weight:400'>{{ active }} | {{ mode }}</span> <span class='live'>● LIVE: {{ active }}</span> <span class='drive'>☁️ Drive</span> <span class='auto'>⚡ AUTO</span> <span class='edited'>✏️ Edited Safe</span></div>
<div style='font-size:12px;opacity:.8;margin-top:4px'><span class='wired'>{{ wired }}</span> <span style='opacity:.7'>Wireless: SnapBridge | Wired: USB OTG Cable</span></div>
<div style='font-size:12px;opacity:.7'>Original hindi o-overwrite. Edited sa Edited folder. _VMP = Vien Marquez Photography</div>
<div class='folders'>{% for f in folders %}<a class='fbtn {{ 'on' if f==active else '' }}' href='/set_folder/{{ f }}?mode={{ mode }}'>📁 {{ f }}</a>{% endfor %}</div>
<div style='font-size:12px;opacity:.6;display:flex;gap:8px;align-items:center;flex-wrap:wrap'>
<span>{{ files|length }} pics sa {{ active }}</span>
<button id='refreshBtn' class='btn btn-on' onclick='toggleRefresh()' style='padding:4px 10px;font-size:12px'>🔄 Auto Refresh 3s: ON</button>
<span id='refreshTimer' style='opacity:.6'></span>
</div>
<div style='display:flex;gap:6px;flex-wrap:wrap;margin-top:6px'>
<button class='btn' onclick="showFolderQR('online')">🌐 ONLINE QR - {{ active }} - May Internet, Laging Buhay</button>
<button class='btn btn2' onclick="showFolderQR('local')">📶 LOCAL QR - {{ active }} - No Internet, Same WiFi Lang</button>
{% if mode=='admin' %}<button class='btn btn-drive' onclick="if(confirm('Upload buong folder {{ active }} sa Google Drive?')) location.href='/drive_upload_folder/{{ active }}?mode=admin'">☁️ Upload Buong Folder sa Drive</button>{% endif %}
{% if mode=='guest' %}<a href='/find_my_shots?folder={{ active }}&mode=guest'><button class='btn' style='background:#ffcc00;color:#000;font-weight:700'>🔍 Find My Photos - Hanapin Pics Ko</button></a>{% endif %}
</div>
{% if mode=='admin' %}
<form method='POST' action='/create_folder?mode=admin' style='display:inline'><input name='name' placeholder='New Folder - hal. Binyag'><button class='btn btn2'>+ Folder</button></form>
<form method='POST' action='/upload?folder={{ active }}&mode=admin' enctype='multipart/form-data' style='display:inline'><input type='file' name='file' multiple><button class='btn'>Upload</button></form>
<button class='btn btn-danger' onclick="if(confirm('Delete buong folder {{ active }}?')) location.href='/delete_folder/{{ active }}?mode=admin'">🗑 Delete Folder {{ active }}</button>
<div style='font-size:11px;opacity:.5'>Admin Mode - Find My Photos nasa Guest Mode lang</div>
{% else %}
{% if mode=='admin' %}<a href='/?mode=admin'><button class='btn btn2'>Admin</button></a>{% endif %} <a href='/?mode=guest'><button class='btn btn2'>Guest</button></a>
{% endif %}
</div>
<div style='padding:0 8px;display:flex;gap:6px;flex-wrap:wrap;align-items:center'>
<button class='btn btn2' onclick='selectAll(true)'>☑ Select All</button>
<button class='btn btn2' onclick='selectAll(false)'>☐ Unselect All</button>
<span id='selCount' style='font-size:13px;opacity:.7;padding:10px 0'>0 selected</span>
{% if mode=='admin' %}<form method='POST' action='/move_selected/{{ active }}?mode=admin' id='moveForm' style='display:inline'>
<select name='target' id='moveTarget'><option value=''>Move Selected to...</option>{% for f in folders %}{% if f!=active %}<option value='{{ f }}'>{{ f }}</option>{% endif %}{% endfor %}</select>
<button class='btn btn2' type='submit'>Move</button>
</form>{% endif %}
</div>
<div id='bulkBar' class='bar2'>
<span id='bulkText' style='font-size:13px'>0 selected</span>
{% if mode=='admin' %}<button class='btn' onclick='printSelected()'>🖨 Print Selected</button>
<button class='btn btn-drive' onclick='driveSelected()'>☁️ Upload Selected sa Drive</button>
<button class='btn btn-danger' onclick='deleteSelected()'>🗑 Delete Selected</button>{% endif %}
<button class='btn btn2' onclick='selectAll(false)'>Cancel</button>
</div>
<div class='grid'>
{% for f in files %}
<div class='thumbwrap' id='wrap-{{ loop.index0 }}'>
<input type='checkbox' class='chk' value='{{ f }}' onclick='event.stopPropagation(); updateSel(this)'>
<img class='thumb' loading='lazy' src='/thumb/{{ active }}/{{ f }}' onclick='openP({{ loop.index0 }})'>
</div>
{% endfor %}
</div>
<div id='folderQRModal' class='qrFolderModal' onclick='if(event.target==this) hideFolderQR()'>
<div style='background:#fff;padding:16px;border-radius:14px;text-align:center;max-width:90%'>
<div style='color:#111;font-weight:700'>📁 {{ active }} - Guest Gallery</div>
<img id='folderQRImg' src='/qr_folder/{{ active }}' style='width:220px;height:220px;display:block;margin:10px auto'>
<div style='color:#111;font-size:11px;word-break:break-all' id='folderQRLink'></div>
<button class='btn btn2' onclick='hideFolderQR()'>Close</button>
<a href='/qr_folder/{{ active }}' download><button class='btn'>⬇ Download QR</button></a>
</div>
</div>
<div id='modal' class='modal' onclick='if(event.target==this) closeP()'>
<img id='big' class='big' src=''>
{% if mode=='guest' %}<div style='font-size:12px;opacity:.6;margin-top:8px'>Guest View - Preview lang, Full Size nasa Drive</div>{% endif %}
<div class='bar'><button class='btn btn2' onclick='prev()'>◀ Prev</button><span id='count' class='count'></span><button class='btn btn2' onclick='next()'>Next ▶</button></div>
<div id='name' style='font-size:13px;opacity:.8'></div>
<div style='display:flex;gap:10px;align-items:flex-start;margin-top:10px;flex-wrap:wrap;justify-content:center'>
<div class='qrbox'><img id='qr' src=''><span>Scan to view this pic</span></div>
<div style='display:flex;flex-direction:column'>
<a id='dl' href='' download><button class='btn'>⬇ Download Preview - pang-FB</button></a>
<a id='dlfull' href='' download><button class='btn btn-drive'>⬇ Download Full Size - Drive, pang-Print</button></a>
{% if mode=='admin' %}
<button class='btn btn-drive' onclick='driveOne()'>☁️ Upload This Pic sa Drive</button>
<a id='dlqr' href='' target='_blank'><button class='btn btn2'>⬇ Download QR</button></a>
<a id='full' href='' target='_blank'><button class='btn btn2'>🔍 Full Size</button></a>
<a id='prt' href='' target='_blank'><button class='btn btn2'>🖨 Print</button></a>
<a id='edit' href=''><button class='btn btn2'>✏️ Edit - Bagong file sa Edited</button></a>
<form id='presetForm' method='POST' action='' style='margin-top:6px'><select name='preset'><option value='original'>Original</option><option value='portrait'>Portrait</option><option value='studio'>Studio</option><option value='cinematic'>Cinematic</option><option value='soft_glow'>Soft Glow</option><option value='light_bright'>Light & Bright</option><option value='vivid_party'>Vivid Party</option><option value='clean_fresh'>Clean & Fresh</option><option value='golden_event'>Golden Event</option><option value='bw_classic'>B&W Classic</option><option value='moody_night'>Moody Night</option><option value='pastel_dream'>Pastel Dream</option></select><button class='btn btn2'>Apply Preset - Save sa Edited</button></form>
<button class='btn btn2' onclick='delPhoto()'>🗑 Delete Pic</button>
{% endif %}
<button class='btn btn2' onclick='closeP()'>✕ Close</button>
</div></div></div>
<script>
let FILES = {{ files_json|safe }};
let ACT = "{{ active }}";
let MODE = "{{ mode }}";
let idx = 0;
// === AUTO REFRESH 20 SECS WITH ON/OFF ===
let refreshOn = localStorage.getItem('autoRefresh') !== 'off';
let refreshSecs = 1;
let refreshCountdown = refreshSecs;
let refreshInterval = null;
let lastStamp=null;
function addNew(d){if(d.folder!==ACT||!d.file||FILES.includes(d.file))return;FILES.unshift(d.file);let w=document.createElement('div');w.className='thumbwrap';let im=document.createElement('img');im.className='thumb';im.src='/thumb/'+ACT+'/'+d.file;w.appendChild(im);let g=document.querySelector('.grid');g.insertBefore(w,g.firstChild);document.querySelectorAll('.grid .thumb').forEach((e,i)=>e.onclick=()=>openP(i));} function checkLatest(){fetch('/api/latest').then(r=>r.json()).then(d=>{let s=d.count+'-'+d.latest;if(lastStamp===null){lastStamp=s;}else if(s!==lastStamp){lastStamp=s;addNew(d);}refreshCountdown=refreshSecs;}).catch(()=>{refreshCountdown=refreshSecs;});}
checkLatest();

function updateRefreshBtn(){
  let btn = document.getElementById('refreshBtn');
  if(refreshOn){ btn.innerText = '🔄 Auto Refresh 3s: ON'; btn.className='btn btn-on'; btn.style.padding='4px 10px'; btn.style.fontSize='12px'; }
  else { btn.innerText = '⏸ Auto Refresh 3s: OFF'; btn.className='btn btn-off'; btn.style.padding='4px 10px'; btn.style.fontSize='12px'; document.getElementById('refreshTimer').innerText=''; }
}
function toggleRefresh(){
  refreshOn = !refreshOn;
  localStorage.setItem('autoRefresh', refreshOn ? 'on' : 'off');
  refreshCountdown = refreshSecs;
  updateRefreshBtn();
}
function startRefreshTimer(){
  updateRefreshBtn();
  refreshInterval = setInterval(function(){
    if(!refreshOn) return;
    if(document.getElementById('modal').classList.contains('show')) return;
    if(MODE=='admin' && typeof getSel==='function' && getSel().length>0) return;
    refreshCountdown--;
    document.getElementById('refreshTimer').innerText = 'refresh in ' + refreshCountdown + 's';
    if(refreshCountdown <= 0){ checkLatest(); }
  }, 1000);
}
startRefreshTimer();

function showFolderQR(type){
  type = type || 'online';
  let qrSrc = '/qr_folder/' + ACT + '?type=' + type + '&t=' + Date.now();
  document.getElementById('folderQRImg').src = qrSrc;
  if(type=='local'){
    document.getElementById('folderQRLink').innerText = 'LOCAL QR (no internet): ' + location.origin + '/guest/' + ACT;
  } else {
    document.getElementById('folderQRLink').innerText = 'ONLINE QR (GitHub): https://dvjvboi.github.io/foto-studio/?folder=' + ACT;
  }
  // FIX BUG: Download QR, same type din dapat, hindi laging online
  let modal = document.getElementById('folderQRModal');
  let links = modal.querySelectorAll('a');
  links.forEach(function(a){
    if(a.innerText.includes('Download') || a.href.includes('qr_folder') || a.id.toLowerCase().includes('download') || a.id.toLowerCase().includes('dl')){
      a.href = '/qr_folder/' + ACT + '?type=' + type;
      a.setAttribute('download', ACT + '-' + type + '-QR.png');
    }
  });
  // Kung may specific id yung download button mo
  ['folderQRDownload','dlFolderQR','downloadQR','folderQRDl'].forEach(function(id){
    let el = document.getElementById(id);
    if(el){
      el.href = '/qr_folder/' + ACT + '?type=' + type;
      el.setAttribute('download', ACT + '-' + type + '-QR.png');
    }
  });
  modal.classList.add('show');
}
function hideFolderQR(){ document.getElementById('folderQRModal').classList.remove('show'); }
function getSel(){ let out=[]; document.querySelectorAll('.chk:checked').forEach(c=>out.push(c.value)); return out; }
function updateSel(cb){ let wrap = cb.closest('.thumbwrap'); if(cb.checked) wrap.classList.add('selected'); else wrap.classList.remove('selected'); let n = getSel().length; let el = document.getElementById('selCount'); if(el) el.innerText = n + ' selected'; let b = document.getElementById('bulkText'); if(b) b.innerText = n + ' selected'; let bar = document.getElementById('bulkBar'); if(bar) bar.classList.toggle('show', n>0); }
function selectAll(on){ document.querySelectorAll('.chk').forEach(c=>{ c.checked=on; let w=c.closest('.thumbwrap'); if(on) w.classList.add('selected'); else w.classList.remove('selected'); }); let n = getSel().length; let el = document.getElementById('selCount'); if(el) el.innerText = n + ' selected'; let b = document.getElementById('bulkText'); if(b) b.innerText = n + ' selected'; let bar = document.getElementById('bulkBar'); if(bar) bar.classList.toggle('show', n>0); }
function deleteSelected(){ let sel = getSel(); if(sel.length==0) return; if(!confirm('Delete '+sel.length+' pics?')) return; let form = document.createElement('form'); form.method='POST'; form.action='/bulk_delete/'+ACT+'?mode='+MODE; sel.forEach(v=>{ let i=document.createElement('input'); i.type='hidden'; i.name='sel'; i.value=v; form.appendChild(i); }); document.body.appendChild(form); form.submit(); }

function zipPost(kind,sel,all){ let form=document.createElement('form'); form.method='POST'; form.action='/download_zip/'+ACT; let k=document.createElement('input'); k.type='hidden'; k.name='kind'; k.value=kind; form.appendChild(k); if(all){ let a=document.createElement('input'); a.type='hidden'; a.name='all'; a.value='1'; form.appendChild(a); } sel.forEach(v=>{ let i=document.createElement('input'); i.type='hidden'; i.name='sel'; i.value=v; form.appendChild(i); }); document.body.appendChild(form); form.submit(); }
function downloadSelected(kind){ let sel=getSel(); if(sel.length==0) return; if(sel.length>=10){ zipPost(kind,sel,false); return; } sel.forEach((f,i)=>{ setTimeout(()=>{ let a=document.createElement('a'); a.href=(kind=='full'?'/download_full/':'/download/')+ACT+'/'+encodeURIComponent(f); a.download=f; document.body.appendChild(a); a.click(); a.remove(); },i*800); }); }
function downloadFolder(kind){ if(confirm('I-zip buong folder ('+kind+')?')) zipPost(kind,[],true); }
(function(){ let bar=document.getElementById('bulkBar'); if(bar){ [['⬇ Preview','preview'],['⬇ Full','full']].forEach(x=>{ let b=document.createElement('button'); b.innerText=x[0]; b.onclick=()=>downloadSelected(x[1]); bar.appendChild(b); }); let d=document.createElement('div'); d.style.cssText='display:flex;gap:8px;margin:8px 0'; [['⬇ Folder Preview','preview'],['⬇ Folder Full','full']].forEach(x=>{ let b=document.createElement('button'); b.innerText=x[0]; b.onclick=()=>downloadFolder(x[1]); d.appendChild(b); }); bar.after(d); } })();
function printSelected(){ let sel = getSel(); if(sel.length==0) return; let url = '/bulk_print/'+ACT+'?files='+sel.map(encodeURIComponent).join(','); window.open(url, '_blank'); }
function driveSelected(){ let sel = getSel(); if(sel.length==0) return; if(!confirm('Upload '+sel.length+' pics sa Google Drive?')) return; let form = document.createElement('form'); form.method='POST'; form.action='/drive_upload_selected/'+ACT+'?mode='+MODE; sel.forEach(v=>{ let i=document.createElement('input'); i.type='hidden'; i.name='sel'; i.value=v; form.appendChild(i); }); document.body.appendChild(form); form.submit(); }
function driveOne(){ if(confirm('Upload this pic sa Google Drive?')) location.href='/drive_upload_one/'+ACT+'/'+encodeURIComponent(FILES[idx])+'?mode='+MODE; }
let moveForm = document.getElementById('moveForm');
if(moveForm){ moveForm.addEventListener('submit', function(e){ let sel = getSel(); if(sel.length==0){ e.preventDefault(); alert('Check ka muna ng pics'); return; } if(!document.getElementById('moveTarget').value){ e.preventDefault(); alert('Pili ka ng folder'); return; } sel.forEach(v=>{ let i=document.createElement('input'); i.type='hidden'; i.name='sel'; i.value=v; moveForm.appendChild(i); }); }); }
function show(i){ idx = (i+FILES.length)%FILES.length; let f = FILES[idx]; document.getElementById('big').src = '/photo/'+ACT+'/'+encodeURIComponent(f); document.getElementById('name').innerText = f; document.getElementById('count').innerText = (idx+1)+' / '+FILES.length; document.getElementById('qr').src = '/qr/'+ACT+'/'+encodeURIComponent(f); document.getElementById('dl').href = '/download/'+ACT+'/'+encodeURIComponent(f); document.getElementById('dlfull').href = '/download_full/'+ACT+'/'+encodeURIComponent(f); let dqr = document.getElementById('dlqr'); if(dqr) dqr.href = '/qr/'+ACT+'/'+encodeURIComponent(f); let full = document.getElementById('full'); if(full) full.href = '/photo/'+ACT+'/'+encodeURIComponent(f); let prt = document.getElementById('prt'); if(prt) prt.href = '/print/'+ACT+'/'+encodeURIComponent(f); let e = document.getElementById('edit'); if(e) e.href = '/edit/'+ACT+'/'+encodeURIComponent(f); let tp=document.getElementById('tpl'); if(!tp&&e){tp=e.cloneNode();tp.id='tpl';tp.innerText='🎨 Templates';e.after(tp);} if(tp)tp.href='/tpl/'+ACT+'/'+encodeURIComponent(f); let pf = document.getElementById('presetForm'); if(pf) pf.action = '/preset/'+ACT+'/'+encodeURIComponent(f)+'?mode='+MODE; document.getElementById('modal').classList.add('show'); document.body.style.overflow='hidden'; }
function openP(i){ show(i); }
function closeP(){ document.getElementById('modal').classList.remove('show'); document.body.style.overflow='auto'; }
function prev(){ show(idx-1); }
function next(){ show(idx+1); }
function delPhoto(){ if(confirm('Delete this pic?')) location.href='/delete_photo/'+ACT+'/'+encodeURIComponent(FILES[idx])+'?mode='+MODE; }
let sx=0;
document.addEventListener('touchstart',e=>{sx=e.touches[0].clientX},{passive:true});
document.addEventListener('touchend',e=>{ if(!document.getElementById('modal').classList.contains('show')) return; let dx=e.changedTouches[0].clientX-sx; if(dx>50) prev(); if(dx<-50) next(); });
document.addEventListener('keydown',e=>{ if(!document.getElementById('modal').classList.contains('show')) return; if(e.key==='ArrowLeft') prev(); if(e.key==='ArrowRight') next(); if(e.key==='Escape') closeP(); });
</script><style>
body{background:#0b0b0f;padding-bottom:78px}
.top{padding:10px 12px;background:rgba(11,11,15,.96);backdrop-filter:blur(8px)}
.grid{grid-template-columns:repeat(3,1fr);gap:3px;padding:3px}
.thumbwrap{border-radius:4px}
.folders{padding:6px 0 2px}.fbtn{border-radius:999px;padding:7px 13px}
#bulkBar{position:fixed;left:8px;right:8px;bottom:72px;top:auto;z-index:60;border-radius:16px;box-shadow:0 8px 30px #000}
#nav{position:fixed;left:0;right:0;bottom:0;height:64px;background:#15151c;border-top:1px solid #262633;display:flex;z-index:70}
#nav button{flex:1;background:none;border:0;color:#8b8b9e;font-size:11px}
#nav button.on{color:#ffcc00;font-weight:700}
.panel{display:none;position:fixed;left:10px;right:10px;bottom:72px;z-index:65;background:#17171f;border:1px solid #2a2a38;border-radius:18px;padding:14px;box-shadow:0 12px 40px #000;max-height:62vh;overflow:auto}
.panel.show{display:block}.panel h3{margin:0 0 10px;font-size:15px}
.panel .btn,.panel form{display:block;width:100%;margin:7px 0;text-align:left}
.panel input,.panel select{width:100%;margin:4px 0}
</style>
<script>
(function(){
var panels={};
['home','import','settings'].forEach(function(k){var d=document.createElement('div');d.className='panel';d.id='panel-'+k;d.innerHTML='<h3>'+({home:'🏠 Home',import:'📥 Import',settings:'⚙️ Settings'}[k])+'</h3>';document.body.appendChild(d);panels[k]=d;});
var top=document.querySelector('.top');
if(top){Array.from(top.children).forEach(function(el,i){
 if(i===0||el.classList.contains('folders')||el.textContent.includes('pics sa'))return;
 if(el.querySelector&&el.querySelector('.folders'))return;
 var items=(el.children&&el.children.length&&!el.matches('form,button,a'))?Array.from(el.children):[el];
 items.forEach(function(it){var t=it.textContent||'';
  if(/QR|Find My|Wireless|Original|Admin Mode|LIVE/.test(t))panels.home.appendChild(it);
  else if(/Upload|Folder|create_folder/.test(t)||it.querySelector&&it.querySelector('input[type=file]'))panels.import.appendChild(it);
  else if(/Delete Folder|Auto Refresh/.test(t))panels.settings.appendChild(it);
  else if(/Select All|Unselect|Move/.test(t))panels.settings.appendChild(it);
 });
});}
document.querySelectorAll('button').forEach(function(b){if(/Folder Preview|Folder Full/.test(b.textContent))panels.import.appendChild(b);});
var nav=document.createElement('div');nav.id='nav';
[['home','🏠<br>Home'],['gallery','🖼️<br>Gallery'],['import','📥<br>Import'],['settings','⚙️<br>Settings']].forEach(function(x){
 var b=document.createElement('button');b.innerHTML=x[1];if(x[0]=='gallery')b.className='on';
 b.onclick=function(){var was=panels[x[0]]&&panels[x[0]].classList.contains('show');document.querySelectorAll('#nav button').forEach(function(y){y.classList.remove('on')});if(!was)b.classList.add('on');
  Object.values(panels).forEach(function(p){p.classList.remove('show')});
  if(panels[x[0]]&&!was)panels[x[0]].classList.add('show'); else window.scrollTo({top:0,behavior:'smooth'});};
 nav.appendChild(b);});
document.body.appendChild(nav);
})();
</script>
<style>
#moveForm{display:none!important}
#selbar{position:fixed;left:10px;bottom:72px;z-index:66;display:flex;gap:6px;background:rgba(21,21,28,.94);border:1px solid #2a2a38;border-radius:999px;padding:5px;box-shadow:0 8px 24px #000}
#selbar .btn{margin:0;border-radius:999px;padding:7px 12px}
#bulkBar{bottom:128px}
</style>
<script>
(function(){
var settings=document.getElementById('panel-settings');
var home=document.getElementById('panel-home');
if(settings){
 document.querySelectorAll('button').forEach(function(b){
  if(/ONLINE QR|LOCAL QR/.test(b.textContent))settings.appendChild(b);});
 if(home)Array.from(home.children).forEach(function(el){
  if(/Wireless|SnapBridge|Wired|USB OTG|WIRED|WI-FI/i.test(el.textContent))settings.appendChild(el);});
 var qrBtns=[].filter.call(settings.querySelectorAll('button'),function(b){return /ONLINE QR|LOCAL QR/.test(b.textContent)});
function paintQr(){var m=localStorage.getItem('qrMode')||'online';qrBtns.forEach(function(b){var on=(m=='online')==/ONLINE/.test(b.textContent);b.style.background=on?'#1f9d55':'';b.style.color=on?'#fff':'';b.style.outline=on?'3px solid #7dffb0':'';b.style.fontWeight=on?'800':'';});}
qrBtns.forEach(function(b){b.addEventListener('click',function(){localStorage.setItem('qrMode',/ONLINE/.test(b.textContent)?'online':'local');paintQr();});});
paintQr();
var h=document.createElement('div');
h.innerHTML='<h3>🎨 Auto Template</h3><button id="autoTplBtn" style="width:100%;padding:14px;border-radius:12px;font-size:16px">Use Auto Template: ...</button><div id="autoTplBox" style="display:none;margin-top:10px"><input id="autoTplText" placeholder="Text sa template (optional)" style="width:100%;padding:12px;border-radius:10px;box-sizing:border-box;margin-bottom:8px"><div id="autoTplGrid" style="display:grid;grid-template-columns:1fr 1fr;gap:8px"></div><button id="autoTplOff" style="width:100%;padding:12px;border-radius:12px;margin-top:8px">Turn OFF Auto Template</button></div>';
settings.appendChild(h);
var autoState={enabled:0,key:'gold',text:''};
function paintAuto(){var b=document.getElementById('autoTplBtn');b.textContent='Use Auto Template: '+(autoState.enabled?'ON ✅':'OFF');b.style.background=autoState.enabled?'#1f9d55':'';b.style.color=autoState.enabled?'#fff':'';document.querySelectorAll('#autoTplGrid button').forEach(function(x){var on=x.dataset.key==autoState.key&&autoState.enabled;x.style.background=on?'#1f9d55':'';x.style.color=on?'#fff':'';x.style.outline=on?'3px solid #7dffb0':'';});}
function loadAuto(){fetch('/auto_tpl').then(function(r){return r.json()}).then(function(d){autoState=d;document.getElementById('autoTplText').value=d.text||'';var g=document.getElementById('autoTplGrid');g.innerHTML='';d.templates.forEach(function(t){var b=document.createElement('button');b.dataset.key=t[0];b.innerHTML=t[1]+'<br><small>'+t[2]+'</small>';b.style.cssText='padding:12px;border-radius:12px;font-size:14px';b.onclick=function(){var f=new FormData();f.append('enabled','1');f.append('key',t[0]);f.append('text',document.getElementById('autoTplText').value);fetch('/auto_tpl',{method:'POST',body:f}).then(loadAuto);};g.appendChild(b);});paintAuto();});}
document.getElementById('autoTplBtn').onclick=function(){var box=document.getElementById('autoTplBox');box.style.display=box.style.display=='none'?'block':'none';loadAuto();};
document.getElementById('autoTplOff').onclick=function(){var f=new FormData();f.append('enabled','0');fetch('/auto_tpl',{method:'POST',body:f}).then(loadAuto);};
loadAuto();

}
var bar=document.createElement('div');bar.id='selbar';
document.querySelectorAll('button').forEach(function(b){
 if(/Select All|Unselect All/.test(b.textContent)&&!b.closest('#bulkBar'))bar.appendChild(b);});
document.body.appendChild(bar);
})();
</script>
<style>
body.guest{padding-bottom:72px}
body.guest .folders,body.guest .panel,body.guest #selbar{display:none!important}
body.guest .top{background:#111;padding:12px}
body.guest #localToolbar{background:transparent;border:0;padding:8px 0 2px}
body.guest #localToolbar button{border-radius:999px;padding:9px 14px}
body.guest .grid{gap:3px;padding:3px}
</style>
<script>
(function(){
var top=document.querySelector('.top');
var guest=top&&/\|\s*guest/.test(top.textContent);
var navBtns=document.querySelectorAll('#nav button');
if(navBtns.length>=2){
 navBtns[0].onclick=function(){location.href='/?mode=admin';};
 navBtns[1].onclick=function(){location.href='/?mode=guest';};
}
if(!guest)return; if(navBtns[0])navBtns[0].style.display='none';
document.body.classList.add('guest');
if(navBtns.length>=4){navBtns[2].style.display='none';navBtns[3].style.display='none';}
navBtns.forEach(function(b){b.classList.remove('on')}); if(navBtns[1])navBtns[1].classList.add('on');
document.querySelectorAll('.top > div, .top button, .top a').forEach(function(el){
 var t=el.textContent||'';
 if(/Wireless:|Original hindi|ONLINE QR|LOCAL QR|Folder Preview|Folder Full/.test(t))el.style.display='none';
 if(/^(Admin|Guest)$/.test(t.trim()))el.style.display='none';
});
var title=top&&top.children[0];
if(title)title.innerHTML='📸 MY FOTO STUDIO <span style="opacity:.55;font-weight:400">Guest Gallery</span> <span class="drive">💧 DRIVE</span>';
})();
</script>
<style>
#gbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}
#gbar button{padding:11px 16px;border-radius:10px;border:1px solid #333;background:#1c1c1c;color:#fff;font-size:15px}
#gbar .yellow{background:#ffcc00;color:#000;font-weight:700;border:0}
#gcount{opacity:.85}
#bulkText,#selCount{display:none}
.wired{display:none!important}
</style>
<script>
(function(){
var top=document.querySelector('.top'); if(!top||!document.body.classList.contains('guest'))return;
document.querySelectorAll('.wired').forEach(function(e){e.style.display='none'});
document.querySelectorAll('.top span,.top div').forEach(function(e){
 if(/WIRED READY|Wireless:|SnapBridge/.test(e.textContent)&&e.children.length<3)e.style.display='none';});
var pics=null,folder='';
top.querySelectorAll('span').forEach(function(s){var m=s.textContent.match(/(\d+)\s*pics sa\s*(.+)/);if(m){pics=s;folder=m[2].trim();s.textContent=m[1]+' pics';}});
if(folder&&!document.getElementById('gfolder')){
 var g=document.createElement('div');g.id='gfolder';g.style.cssText='font-size:17px;margin-top:6px';
 g.textContent='🗂️ Gallery: '+folder; top.children[0].after(g);}
var bar=document.createElement('div');bar.id='gbar';
function mk(txt,cls,fn){var b=document.createElement('button');b.textContent=txt;if(cls)b.className=cls;b.onclick=fn;bar.appendChild(b);return b;}
mk('🔍 Find My Photos','yellow',function(){location.href='/find_my_shots?folder='+encodeURIComponent(folder)+'&mode=guest';});
mk('📷 QR for this Gallery','',function(){if(window.showFolderQR)showFolderQR('online');});
var cnt=document.createElement('span');cnt.id='gcount';cnt.textContent='0 selected';bar.appendChild(cnt);
var lt=document.getElementById('localToolbar');
function reuse(re,label,cls){if(!lt)return null;var f=null;
 lt.querySelectorAll('button').forEach(function(b){if(re.test(b.textContent))f=b;});
 if(f){f.textContent=label;if(cls)f.className=cls;bar.appendChild(f);} return f;}
reuse(/Select All/,'☑ Select All','');
reuse(/Clear|Unselect/,'Clear','');
mk('Select All','',function(){document.querySelectorAll('.chk').forEach(function(c){c.checked=true;c.dispatchEvent(new Event('change'))})});mk('Clear','',function(){document.querySelectorAll('.chk').forEach(function(c){c.checked=false;c.dispatchEvent(new Event('change'))})});if(!reuse(/Download Selected/,'⬇ Download Selected','yellow')){mk('Download Selected','yellow',function(){downloadSelected('preview')});}
if(lt)lt.style.display='none';
top.appendChild(bar);
setInterval(function(){cnt.textContent=document.querySelectorAll('.chk:checked').length+' selected';},500);
})();
</script>
<script>
(function(){var last=null;function toast(msg,ok){var t=document.createElement('div');t.textContent=msg;t.style.cssText='position:fixed;top:70px;left:50%;transform:translateX(-50%);z-index:9999;background:'+(ok?'#14532d':'#7f1d1d')+';color:#fff;padding:12px 20px;border-radius:12px;font-weight:700;box-shadow:0 4px 20px rgba(0,0,0,.5)';document.body.appendChild(t);setTimeout(function(){t.remove()},4000)}
function check(){fetch('/wired_status').then(function(r){return r.text()}).then(function(x){var c=x.indexOf('Connected')>-1;if(last!==null&&c!==last)toast(c?'📷 Camera Connected':'📷 Camera Disconnected',c);if(last===null)toast(c?'📷 Camera Connected':'📷 Camera Disconnected',c);last=c}).catch(function(){})}
check();setInterval(check,5000);})();
</script>

<script>
(function(){
let AC=null,lastCount=null;
function unlock(){try{AC=AC||new (window.AudioContext||window.webkitAudioContext)();AC.resume();}catch(e){}}
document.addEventListener('click',unlock);document.addEventListener('touchstart',unlock);
function beep(){if(!AC)return;let o=AC.createOscillator(),g=AC.createGain();o.frequency.value=880;g.gain.value=0.15;o.connect(g);g.connect(AC.destination);o.start();setTimeout(()=>o.stop(),250);}
function badge(){
 fetch('/api/uploaded').then(r=>r.json()).then(up=>{
  let set=new Set(up);
  document.querySelectorAll("img[src*='/thumb/']").forEach(img=>{
   let key=decodeURIComponent(img.getAttribute('src').split('/thumb/')[1]||'');
   let card=img.parentElement; if(!card)return;
   card.style.position='relative';
   let b=card.querySelector('.upbadge');
   if(!b){b=document.createElement('span');b.className='upbadge';b.style.cssText='position:absolute;bottom:6px;left:6px;z-index:5;padding:3px 8px;border-radius:12px;font-size:12px;font-weight:bold;color:#fff';card.appendChild(b);}
   let ok=set.has(key);
   b.textContent=ok?'✓ Drive':'⏳ Upload';
   b.style.background=ok?'rgba(46,160,67,.92)':'rgba(230,140,0,.92)';
  });
 }).catch(()=>{});
 fetch('/api/latest').then(r=>r.json()).then(d=>{
  if(lastCount!==null && d.count>lastCount) beep();
  lastCount=d.count;
 }).catch(()=>{});
}
badge();setInterval(badge,3000);
})();
</script>
</body></html>"""

@app.route("/")
def index():
    mode = request.args.get("mode", session.get("mode", "guest"))
    session["mode"] = mode
    a = active_folder()
    if a not in folders():
        a = "Z5"
        set_active_persistent(a)
    fl = files_in(a)
    return render_template_string(HTML, folders=folders(), active=a, files=fl, files_json=json.dumps(fl), mode=mode, wired=wired_status())

@app.route("/guest/<folder>")
def guest_folder(folder):
    if folder not in folders():
        folder = "Z5"
    set_active_persistent(folder)
    session["mode"] = "guest"
    return redirect("/?mode=guest")

def lan_ip():
    import subprocess,re
    try:
        out=subprocess.check_output(["ip","-o","-4","addr","show"],text=True)
    except Exception:
        return "127.0.0.1"
    cands=[]
    for line in out.splitlines():
        m=re.search(r"\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)",line)
        if not m: continue
        iface,ip=m.groups()
        if ip.startswith("127."): continue
        score=0
        if ip=="192.168.43.1": score+=100
        if iface.startswith(("ap","wlan")): score+=50
        if ip.startswith("192.168."): score+=30
        elif ip.startswith("10."): score+=20
        elif ip.startswith("172."): score+=10
        cands.append((score,ip))
    return max(cands)[1] if cands else "127.0.0.1"
@app.route("/qr_folder/<folder>")
def qr_folder(folder):
    try:
        import qrcode
        qr_type = request.args.get("type", "online")
        if qr_type == "local":
            base = "http://" + lan_ip() + ":5000"
            url = base + "/guest/" + urllib.parse.quote(folder)
        else:
            url = ONLINE_GUEST_URL + "?folder=" + urllib.parse.quote(folder)
        print("QR_GENERATED", qr_type, url)
        img = qrcode.make(url)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")
    except Exception as e:
        return str(e), 500


@app.route("/set_folder/<name>")
def set_folder(name):
    if name in folders():
        set_active_persistent(name)
    return redirect("/?mode=" + request.args.get("mode", "guest"))

@app.route("/create_folder", methods=["POST"])
def create_folder():
    n = request.form.get("name", "").strip()
    if n and n != "Z5":
        (BASE / n).mkdir(exist_ok=True)
        set_active_persistent(n)
    return redirect("/?mode=admin")

@app.route("/upload", methods=["POST"])
def upload():
    folder = request.args.get("folder", "Default")
    dest = BASE / folder if folder != "Z5" else WATCH_FOLDER
    dest.mkdir(parents=True, exist_ok=True)
    for f in request.files.getlist("file"):
        if f.filename:
            f.save(dest / f.filename)
            if folder == "Z5":
                m = load_map(); m[f.filename] = "Z5"; save_map(m)
    return redirect("/?mode=admin")

@app.route("/drive_upload_one/<folder>/<fname>")
def drive_upload_one_route(folder, fname):
    src = file_path(folder, fname) / fname
    if not src.exists():
        return f"Hindi makita {fname}. <a href='/?mode=admin'>Back</a>"
    drive_upload_async([src], folder)
    return f"Uploading {fname} sa Drive. <a href='/?mode=admin'>Back</a>"

@app.route("/drive_upload_selected/<folder>", methods=["POST"])
def drive_upload_selected(folder):
    sel = request.form.getlist("sel")
    paths = [file_path(folder, n) / n for n in sel if (file_path(folder, n) / n).exists()]
    drive_upload_async(paths, folder)
    return f"Uploading {len(paths)} pics sa Drive. <a href='/?mode=admin'>Back</a>"

@app.route("/drive_upload_folder/<folder>")
def drive_upload_folder(folder):
    paths = [file_path(folder, n) / n for n in files_in(folder) if (file_path(folder, n) / n).exists()]
    drive_upload_async(paths, folder)
    return f"Uploading buong folder {folder} ({len(paths)} pics). <a href='/?mode=admin'>Back</a>"

@app.route("/move_selected/<folder>", methods=["POST"])
def move_selected(folder):
    target = request.form.get("target", "")
    sel = request.form.getlist("sel")
    if not target or target not in folders():
        return redirect("/?mode=admin")
    m = load_map()
    for name in sel:
        try:
            src_preview = BASE / folder / name
            if src_preview.exists() and folder != "Z5":
                (BASE / target).mkdir(exist_ok=True)
                shutil.move(str(src_preview), str(BASE / target / name))
            else:
                m[name] = target
        except Exception:
            m[name] = target
    save_map(m)
    set_active_persistent(target)
    return redirect("/?mode=admin")

@app.route("/bulk_delete/<folder>", methods=["POST"])
def bulk_delete(folder):
    sel = request.form.getlist("sel")
    m = load_map()
    for name in sel:
        try:
            loc = find_file_location(name)
            if (loc / name).exists() and m.get(name) == folder:
                (loc / name).unlink(missing_ok=True)
                m.pop(name, None)
            elif (BASE / folder / name).exists():
                (BASE / folder / name).unlink(missing_ok=True)
        except Exception:
            pass
    save_map(m)
    return redirect("/?mode=admin")

@app.route("/bulk_print/<folder>")
def bulk_print(folder):
    names = [urllib.parse.unquote(x) for x in request.args.get("files", "").split(",") if x]
    out = "<html><head><style>img{width:100%;page-break-after:always}</style></head><body>"
    for n in names:
        out += "<img src='/photo/" + folder + "/" + urllib.parse.quote(n) + "'>"
    out += "<script>window.onload=function(){window.print()}</script></body></html>"
    return out

@app.route("/delete_folder/<name>")
def delete_folder(name):
    if name in ("Default", "Z5", "Edited"):
        return "Hindi pwede burahin Default, Z5 at Edited. <a href='/?mode=admin'>Back</a>"
    m = load_map()
    for k in list(m.keys()):
        if m[k] == name:
            m[k] = "Z5"
    save_map(m)
    shutil.rmtree(BASE / name, ignore_errors=True)
    set_active_persistent("Z5")
    return redirect("/?mode=admin")

@app.route("/thumb/<folder>/<fname>")
def thumb(folder, fname):
    src = file_path(folder, fname) / fname
    try:
        im = ImageOps.exif_transpose(Image.open(src))
        im.thumbnail((400, 533))
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="JPEG", quality=80)
        buf.seek(0)
        return send_file(buf, mimetype="image/jpeg")
    except Exception:
        return send_file(src)

@app.route("/photo/<folder>/<fname>")
def photo(folder, fname):
    return send_from_directory(file_path(folder, fname), fname)

@app.route("/download/<folder>/<fname>")
def download(folder, fname):
    return send_from_directory(file_path(folder, fname), fname, as_attachment=True)

@app.route("/download_full/<folder>/<fname>")
def download_full(folder, fname):
    tmp = drive_download_full(folder, fname)
    if tmp and tmp.exists():
        return send_file(tmp, as_attachment=True, download_name=fname)
    src = file_path(folder, fname) / fname
    if src.exists():
        return send_file(src, as_attachment=True, download_name=fname)
    return f"Hindi pa na-upload sa Drive yung {fname}, hintay 20 sec. <a href='/?mode=guest'>Back</a>"


@app.route("/download_zip/<folder>", methods=["POST"])
def download_zip(folder):
    import zipfile
    kind=request.form.get("kind","preview")
    names=files_in(folder) if request.form.get("all") else request.form.getlist("sel")
    names=[n for n in names if n and "/" not in n]
    if not names: return "Walang napili",400
    buf=io.BytesIO(); added=0
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_STORED) as z:
        for fname in names:
            src=None
            if kind=="full":
                src=drive_download_full(folder,fname)
            if not src or not src.exists():
                src=file_path(folder,fname)/fname
            if src.exists():
                z.write(src,arcname=fname); added+=1
    if not added: return "Walang file na nahanap",404
    buf.seek(0)
    return send_file(buf,mimetype="application/zip",as_attachment=True,download_name=f"{folder}_{kind}.zip")

@app.route("/qr/<folder>/<fname>")
def qr_img(folder, fname):
    try:
        import qrcode
        url = request.host_url.rstrip("/") + "/photo/" + folder + "/" + urllib.parse.quote(fname)
        img = qrcode.make(url)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png", download_name="qr-" + fname + ".png")
    except Exception as e:
        return str(e)

@app.route("/print/<folder>/<fname>")
def print_page(folder, fname):
    return "<html><body style='margin:0;text-align:center'><img src='/photo/" + folder + "/" + urllib.parse.quote(fname) + "' style='width:100%'><script>window.onload=function(){window.print()}</script></body></html>"

@app.route("/delete_photo/<folder>/<fname>")
def delete_photo(folder, fname):
    try:
        m = load_map()
        loc = find_file_location(fname)
        if (loc / fname).exists() and m.get(fname) == folder:
            (loc / fname).unlink(missing_ok=True)
            m.pop(fname, None)
            save_map(m)
        elif (BASE / folder / fname).exists():
            (BASE / folder / fname).unlink(missing_ok=True)
    except Exception:
        pass
    return redirect("/?mode=admin")


PRESETS={'original': [0, 0, 0, 0, 0, 0, 0, 0, 0, 0], 'portrait': [8, -8, -15, 18, 6, 4, 6, 10, 12, 0], 'studio': [4, 14, -10, 8, -4, 0, 4, 28, 0, 0], 'cinematic': [-6, 24, -18, -14, -10, -4, -18, 14, 0, 0], 'soft_glow': [10, -14, -20, 22, 8, 6, -6, -10, 45, 0], 'light_bright': [22, -10, -24, 30, -6, 2, -4, 6, 15, 0], 'vivid_party': [4, 16, -8, 10, 4, 4, 38, 20, 0, 0], 'clean_fresh': [12, 6, -16, 16, -18, -6, 2, 16, 0, 0], 'golden_event': [8, 10, -12, 14, 22, 6, 14, 12, 18, 0], 'bw_classic': [4, 22, -14, 10, 0, 0, 0, 20, 0, 1], 'moody_night': [-14, 26, -10, -22, -8, 0, -12, 18, 0, 0], 'pastel_dream': [16, -18, -18, 26, 6, 10, -22, -6, 30, 0],'jerusalem':[6,6,-12,14,26,4,-6,8,10,0,4,0,8],'mist':[14,-20,-24,28,-8,-4,-20,-8,38,0,8,0,-6],'flourishing':[8,4,-10,16,10,-8,14,6,12,0,4,-4,24],'fashion':[2,20,-8,4,-6,6,-14,34,0,0,0,0,6],'fall':[4,8,-14,10,34,8,12,8,8,0,0,-6,18],'enthusiastic':[10,14,-8,12,8,0,30,16,0,0,6,0,28],'clear':[10,10,-16,20,-10,-2,4,22,0,0,6,0,10],'sakura':[14,-12,-20,24,12,18,-8,-6,34,0,8,8,6],'tokyo':[4,16,-10,8,-18,10,8,20,0,0,0,-8,14],'matcha':[8,-6,-14,18,-4,-16,-10,4,16,0,4,-10,8],'vintage_film':[-2,-8,-20,22,24,6,-24,-10,14,0,-4,0,-10],'noir':[-6,34,-24,-18,0,0,0,26,0,1,-6,0,0]}
PRESET_LABELS={'original': 'Original', 'portrait': 'Portrait', 'studio': 'Studio', 'cinematic': 'Cinematic', 'soft_glow': 'Soft Glow', 'light_bright': 'Light & Bright', 'vivid_party': 'Vivid Party', 'clean_fresh': 'Clean & Fresh', 'golden_event': 'Golden Event', 'bw_classic': 'B&W Classic', 'moody_night': 'Moody Night', 'pastel_dream': 'Pastel Dream','jerusalem':'Jerusalem','mist':'Mist','flourishing':'Flourishing','fashion':'Fashion','fall':'Fall','enthusiastic':'Enthusiastic','clear':'Clear','sakura':'Sakura','tokyo':'Tokyo','matcha':'Matcha','vintage_film':'Vintage Film','noir':'Noir'}
def apply_adjust(im,v):
    import numpy as np
    v=list(v)+[0]*(13-len(v)); b,c,hi,sh,temp,tint,sat,sharp,glow,bw,expo,hue,vib=[float(x) for x in v[:13]]
    a=np.asarray(im).astype(np.float32)/255.0
    a[:,:,0]*=1+temp/400; a[:,:,2]*=1-temp/400; a[:,:,1]*=1-tint/500
    lum=(0.2126*a[:,:,0]+0.7152*a[:,:,1]+0.0722*a[:,:,2])[...,None]
    a+=((1-lum)**2)*(sh/100)*0.35
    a+=(lum**2)*(hi/100)*0.35
    a=a*(1+b/200)
    a=a*(2**(expo/100))
    a=(a-0.5)*(1+c/100)+0.5
    gray=(0.2126*a[:,:,0]+0.7152*a[:,:,1]+0.0722*a[:,:,2])[...,None]
    a=gray+(a-gray)*(1+sat/100)
    if vib:
        mx=a.max(2,keepdims=True); mn=a.min(2,keepdims=True); a=gray+(a-gray)*(1+vib/100*(1-(mx-mn)))
    im=Image.fromarray((np.clip(a,0,1)*255).astype('uint8'))
    if hue:
        hsv=np.asarray(im.convert('HSV')).astype(np.int16); hsv[:,:,0]=(hsv[:,:,0]+hue*255/360)%256; im=Image.fromarray(hsv.astype('uint8'),'HSV').convert('RGB')
    if bw: im=im.convert('L').convert('RGB')
    if glow>0:
        blur=im.filter(ImageFilter.GaussianBlur(max(2,im.width//350)))
        im=Image.blend(im,blur,min(0.65,glow/100))
    if sharp: im=ImageEnhance.Sharpness(im).enhance(1+sharp/100)
    return im
def load_full(folder,fname):
    src=file_path(folder,fname)/fname
    try:
        if src.stat().st_size<500000:
            full=drive_download_full(folder,fname)
            if full and full.exists() and full.stat().st_size>src.stat().st_size: src=full
    except Exception: pass
    return ImageOps.exif_transpose(Image.open(src)).convert('RGB')
def save_edited(im,fname,tag):
    new_name=edited_name(fname,tag); dest=BASE/'Edited'/new_name
    (BASE/'Edited').mkdir(exist_ok=True); im.save(dest,'JPEG',quality=95)
    drive_upload_async([dest],'Edited'); return new_name


# === PRESET FEATURES ===
def load_custom():
    import json
    p=BASE/"custom_presets.json"
    try: return json.loads(p.read_text())
    except Exception: return {}
def all_presets():
    d=dict(PRESETS)
    for k,v in load_custom().items(): d[k]=v["values"]
    return d
def all_labels():
    d=dict(PRESET_LABELS)
    for k,v in load_custom().items(): d[k]=v["label"]
    return d
def load_auto():
    import json
    p=BASE/"auto_edit.json"
    try: return json.loads(p.read_text())
    except Exception: return {"on":False,"preset":"portrait"}


@app.route("/presets_json")
def presets_json():
    import json
    from flask import Response
    return Response(json.dumps({"labels":all_labels(),"auto":load_auto()}),mimetype="application/json")
@app.route("/save_preset/<folder>/<fname>",methods=["POST"])
def save_preset_route(folder,fname):
    import json,re
    name=(request.form.get("custom_name") or "").strip()
    if not name: return "Lagyan ng pangalan preset. <a href='javascript:history.back()'>Back</a>"
    key="custom_"+re.sub(r"[^a-z0-9]+","_",name.lower()).strip("_")
    vals=[float(request.form.get(k,0)) for k in ['brightness','contrast','lights','shadows','temp','tint','saturation','sharpness','glow','bw','exposure','hue','vibrance']]
    d=load_custom(); d[key]={"label":"⭐ "+name,"values":vals}
    (BASE/"custom_presets.json").write_text(json.dumps(d))
    return f"<meta name='viewport' content='width=device-width,initial-scale=1'><body style='background:#0d0d0f;color:#fff;font-family:sans-serif;text-align:center;padding:30px'><h2>✅ Preset Saved</h2><p>{name}</p><a style='color:#ffcc00;font-size:18px' href='/edit/{folder}/{fname}?mode=admin'>Back to Edit</a></body>"
@app.route("/bulk_preset/<folder>",methods=["POST"])
def bulk_preset(folder):
    pr=request.form.get("preset","portrait"); sel=request.form.getlist("sel")
    if pr not in all_presets(): return "Preset wala"
    made=[]
    for f in sel:
        src=file_path(folder,f)/f
        if src.exists(): made.append(apply_preset_to(src,pr))
    return saved_page(f"{all_labels().get(pr,pr)} Applied sa {len(made)}",made[-1]) if made else "Walang napili"
@app.route("/auto_edit_settings",methods=["POST"])
def auto_edit_settings():
    import json
    cfg={"on":request.form.get("on")=="1","preset":request.form.get("preset","portrait")}
    (BASE/"auto_edit.json").write_text(json.dumps(cfg))
    return "OK"
@app.after_request
def inject_preset_ui(resp):
    try:
        if resp.mimetype=="text/html" and b"bulkBar" in resp.data and b"usePresetBtn" not in resp.data:
            js=r"""<script>
fetch('/presets_json').then(r=>r.json()).then(d=>{
 let bar=document.getElementById('bulkBar');
 if(bar&&!document.getElementById('usePresetBtn')){
  let sel=document.createElement('select');sel.id='bulkPreset';
  Object.entries(d.labels).forEach(([k,v])=>{let o=document.createElement('option');o.value=k;o.textContent=v;sel.appendChild(o);});
  let b=document.createElement('button');b.id='usePresetBtn';b.textContent='🎨 Use Preset';
  b.onclick=()=>{let s=getSel();if(!s.length)return;if(!confirm('Apply '+sel.options[sel.selectedIndex].text+' sa '+s.length+' pics?'))return;
   let f=document.createElement('form');f.method='POST';f.action='/bulk_preset/'+ACT+'?mode='+MODE;
   let p=document.createElement('input');p.type='hidden';p.name='preset';p.value=sel.value;f.appendChild(p);
   s.forEach(v=>{let i=document.createElement('input');i.type='hidden';i.name='sel';i.value=v;f.appendChild(i);});
   document.body.appendChild(f);f.submit();};
  bar.appendChild(sel);bar.appendChild(b);}
 let tries=0;let iv=setInterval(()=>{let panel=document.getElementById('panel-settings');tries++;
  if(panel&&!document.getElementById('autoEditBox')){
   let box=document.createElement('div');box.id='autoEditBox';
   box.style.cssText='background:#1c1c20;border-radius:14px;padding:16px;margin:14px 0;text-align:left';
   box.innerHTML='<h3>🎨 Auto Edit</h3><label style="font-size:17px"><input type="checkbox" id="autoOn" style="width:22px;height:22px"> ON - auto edit bagong kuha</label><br><br><select id="autoPreset" style="width:100%;padding:13px;font-size:16px;border-radius:10px"></select><br><br><button id="autoSave" style="width:100%;padding:14px;font-size:16px;border-radius:10px;background:#ffcc00;border:0;font-weight:bold">Save Auto Edit</button><p id="autoMsg" style="color:#aaa">Original sa folder, edited papasok sa Edited.</p>';
   panel.appendChild(box);
   let sel=box.querySelector('#autoPreset');
   Object.entries(d.labels).forEach(([k,v])=>{let o=document.createElement('option');o.value=k;o.textContent=v;sel.appendChild(o);});
   sel.value=d.auto.preset||'portrait';box.querySelector('#autoOn').checked=!!d.auto.on;
   box.querySelector('#autoSave').onclick=()=>{let fd=new FormData();fd.append('on',box.querySelector('#autoOn').checked?'1':'0');fd.append('preset',sel.value);
    fetch('/auto_edit_settings',{method:'POST',body:fd}).then(()=>box.querySelector('#autoMsg').textContent='✅ Saved: Auto Edit '+(box.querySelector('#autoOn').checked?'ON':'OFF')+' - '+sel.options[sel.selectedIndex].text);};
   clearInterval(iv);}
  if(tries>20)clearInterval(iv);},500);
});
</script>"""
            resp.data=resp.data.replace(b"</body>",js.encode()+b"</body>") if b"</body>" in resp.data else resp.data+js.encode()
    except Exception: pass
    return resp

def saved_page(title,new_name):
    return f"""<meta name='viewport' content='width=device-width,initial-scale=1'><style>body{{margin:0;background:#0d0d0f;color:#fff;font-family:sans-serif;text-align:center;padding:18px}}img{{width:100%;max-width:520px;border-radius:16px}}h2{{margin:14px 0 4px}}p{{color:#aaa;word-break:break-all}}.btn{{display:block;max-width:520px;margin:12px auto;padding:16px;border-radius:12px;background:#fff;color:#000;text-decoration:none;font-weight:bold;font-size:17px}}.btn2{{background:#26262b;color:#fff}}</style><div style='font-size:44px'>✅</div><h2>{title}</h2><p>{new_name}<br>Original safe pa rin</p><img src='/photo/Edited/{new_name}'><a class='btn' href='/set_folder/Edited?mode=admin'>View Edited</a><a class='btn btn2' href='/?mode=admin'>Back to Gallery</a>"""

@app.route("/edit/<folder>/<fname>",methods=["GET","POST"])
def edit(folder,fname):
    if request.method=="POST":
        try:
            im=load_full(folder,fname)
            if request.form.get('rotate'): im=im.rotate(-90,expand=True)
            keys=['brightness','contrast','lights','shadows','temp','tint','saturation','sharpness','glow','bw','exposure','hue','vibrance']
            v=[float(request.form.get(k,0) or 0) for k in keys]
            im=apply_adjust(im,v)
            tag=(request.form.get('preset') or 'EDITED').upper()
            new_name=save_edited(im,fname,tag)
            return saved_page("Edited Saved",new_name)
        except Exception as e: return str(e)
    sliders=''.join(f"<div class='sl'><label>{n} <span id='v_{k}'>0</span></label><input type='range' min='-100' max='100' value='0' name='{k}' id='{k}' oninput=\"document.getElementById('v_{k}').textContent=this.value;upd()\"></div>" for k,n in [('brightness','Brightness'),('contrast','Contrast'),('lights','Lights / Highlights'),('shadows','Shadows'),('temp','White Balance Temp (Cool-Warm)'),('tint','White Balance Tint (Green-Magenta)'),('saturation','Saturation'),('sharpness','Sharpness'),('glow','Soft Glow'),('exposure','Exposure'),('hue','Hue'),('vibrance','Vibrance')])
    preset_opts=''.join(f"<option value='{k}'>{v}</option>" for k,v in all_labels().items())
    return f"""<meta name='viewport' content='width=device-width,initial-scale=1'><style>body{{font-family:sans-serif;background:#111;color:#fff;padding:16px}}input[type=range]{{width:100%;height:36px}}.slgrid{{display:grid;grid-template-columns:1fr 1fr;gap:2px 16px}}.sl label{{font-size:14px}}select,button{{width:100%;padding:14px;font-size:17px;margin:10px 0}}</style><h3>Edit - {fname}</h3><img id='prev' src='/photo/{folder}/{fname}' style='width:100%;max-width:560px;border-radius:14px;display:block;margin:0 auto 10px'><form method='POST'><label>Active Preset</label><select name='preset' id='preset' style='color:#e8b34b;background:#222;font-size:19px;font-weight:bold' onchange='setPreset(this.value)'>{preset_opts}</select><div id='activePreset' style='display:none;color:#e8b34b;font-size:17px;margin:6px 0'>Active Preset: None</div><button type='button' onclick='delPreset()' style='background:#7a2020;color:#fff;border:0;padding:10px 18px;font-size:16px;border-radius:10px;margin:6px 0'>🗑 Delete Preset</button><script>function delPreset(){{let n=document.getElementById('preset').value;if(!confirm('Delete preset: '+n+' ?'))return;let f=document.createElement('form');f.method='POST';f.action='/delete_preset';let i=document.createElement('input');i.type='hidden';i.name='name';i.value=n;f.appendChild(i);let b=document.createElement('input');b.type='hidden';b.name='back';b.value=location.pathname;f.appendChild(b);document.body.appendChild(f);f.submit()}}</script><script>window.addEventListener('load',()=>{{let sel=document.getElementById('preset');let updAP=()=>document.getElementById('activePreset').textContent='Active Preset: '+sel.value;sel.addEventListener('change',updAP);let qp=new URLSearchParams(location.search).get('preset');if(qp&&typeof P!=='undefined'&&P[qp]){{sel.value=qp;setPreset(qp)}}updAP()}})</script><script src='/filter.js?v=3'></script><div class='slgrid'>{sliders}</div><input type='hidden' name='bw' id='bw' value='0'><label><input type='checkbox' name='rotate'> Rotate 90</label><input name='custom_name' placeholder='Pangalan ng preset mo' style='width:100%;padding:13px;margin:14px 0 8px;border-radius:10px;font-size:16px;box-sizing:border-box'><button type='submit' formaction='/save_preset/{folder}/{fname}' class='btn' style='background:#26262b;color:#ffcc00'>⭐ Save Preset As</button><button>Save as NEW Edited File</button></form><a href='/?mode=admin' style='color:#fff'>Back</a><script>const P={all_presets()};function upd(){{let g=id=>+document.getElementById(id).value;let b=(1+g('brightness')/200)*Math.pow(2,g('exposure')/100)+g('shadows')/500+g('lights')/500;let c=1+g('contrast')/100;let sat=(1+g('saturation')/100)*(1+g('vibrance')/200);let sep=Math.max(0,g('temp'))/220;let hue=(g('temp')<0?g('temp')/6:0)+g('hue');document.getElementById('prev').style.filter='brightness('+b+') contrast('+c+') saturate('+sat+') sepia('+sep+') hue-rotate('+hue+'deg) grayscale('+g('bw')+')';}}const K=['brightness','contrast','lights','shadows','temp','tint','saturation','sharpness','glow','bw','exposure','hue','vibrance'];function setPreset(n){{let v=P[n];K.forEach((k,i)=>{{let e=document.getElementById(k);if(e){{e.value=v[i]||0;let s=document.getElementById('v_'+k);if(s)s.textContent=v[i]||0;}}}});upd();}}</script>"""
@app.route("/filter.js")
def filter_js():
    return open("filter.js").read(),200,{"Content-Type":"application/javascript"}
@app.route("/preset/<folder>/<fname>",methods=["POST"])
def preset(folder,fname):
    try:
        pr=request.form.get('preset','portrait')
        if pr not in all_presets(): pr='portrait'
        im=apply_adjust(load_full(folder,fname),all_presets()[pr])
        new_name=save_edited(im,fname,pr)
        return saved_page(all_labels().get(pr,pr)+" Saved",new_name)
    except Exception as e: return str(e)

@app.route("/find_my_shots", methods=["GET", "POST"])
def find_my_shots():
    # GUEST MODE LANG - pag admin, redirect
    mode = request.args.get("mode", "guest")
    if mode != "guest":
        return "Find My Photos ay Guest Mode lang parr. <a href='/?mode=guest'>Punta sa Guest Mode</a>"
    folder = request.args.get("folder", "Z5")
    if request.method == "POST":
        f = request.files.get("selfie")
        if not f:
            return redirect("/?mode=guest")
        try:
            import face_recognition, numpy as np
            from PIL import Image as PILImage
            selfie = PILImage.open(f.stream).convert("RGB")
            encs = face_recognition.face_encodings(np.array(selfie))
            if not encs:
                return "No face found sa selfie. <a href='/?mode=guest'>Back</a>"
            target = encs[0]
            matched = []
            for name in files_in(folder):
                try:
                    img = face_recognition.load_image_file(str(file_path(folder, name) / name))
                    for e in face_recognition.face_encodings(img):
                        if face_recognition.compare_faces([target], e, tolerance=0.6)[0]:
                            matched.append(name)
                            break
                except Exception:
                    continue
            out = "<meta name=viewport content='width=device-width,initial-scale=1'><style>body{background:#0b0b0f;color:#fff;font-family:Arial;font-size:20px;padding:16px}img{width:46%!important;margin:1%!important;border-radius:10px}</style><h3>Find My Photos: " + str(len(matched)) + " matched</h3>"
            for m in matched:
                out += "<img src='/thumb/" + folder + "/" + m + "' style='width:30%;margin:4px'>"
            out += "<br><a href='/?mode=guest'>Back to Guest Gallery</a>"
            return out
        except Exception:
            print("FACE SCAN ERROR",repr(e),flush=True)
            out = "<meta name=viewport content='width=device-width,initial-scale=1'><style>body{background:#0b0b0f;color:#fff;font-family:Arial;font-size:20px;padding:20px}</style><h3>Walang matched pic parr, try ibang selfie.</h3>"
            out += "<br><a href='/?mode=guest'>Back</a>"
            return out
    return "<meta name=viewport content='width=device-width,initial-scale=1'><style>h2{font-size:36px}p{font-size:20px}button,input{font-size:20px!important;padding:18px!important}body{font-size:20px;background:#0b0b0f;color:#fff;font-family:Arial;margin:0;display:flex;justify-content:center;padding:40px 16px}.card{background:#1c1c22;border-radius:18px;padding:34px 24px;max-width:94vw;width:94vw;box-sizing:border-box;text-align:center;box-shadow:0 10px 40px #000}input[type=file]{width:100%;background:#111;border:1px solid #333;border-radius:10px;padding:14px;color:#fff;box-sizing:border-box}.y{background:#ffcc00;color:#000;font-weight:700;border:0;border-radius:10px;padding:12px 22px;cursor:pointer}.c{background:#2a2a33;color:#fff;border:0;border-radius:10px;padding:12px 22px;cursor:pointer;margin-left:8px}</style><div class='card'><h2>Find My Photos</h2><div id=res style='font-size:20px;margin:14px 0'></div><script>document.addEventListener('submit',async e=>{e.preventDefault();res.innerHTML='Scanning parr...';let r=await fetch('/api/find/ALL',{method:'POST',body:new FormData(e.target)});let d=await r.json();res.innerHTML=d.error?d.error:('Matched: '+d.count+' pic');let bar=document.createElement('div');bar.style='margin:10px 0';let sa=document.createElement('button');sa.textContent='Select All';sa.style='padding:14px;font-size:18px;border-radius:10px;margin-right:8px';sa.onclick=()=>document.querySelectorAll('.sel').forEach(c=>c.checked=true);let dl=document.createElement('button');dl.textContent='Download Selected';dl.style='padding:14px;font-size:18px;border-radius:10px;background:#e8b34b;border:0';dl.onclick=async()=>{let names=[...document.querySelectorAll('.sel:checked')].map(c=>c.value);if(!names.length){alert('Check ka muna ng pic parr');return}if(names.length<10){for(let n of names){let a=document.createElement('a');a.href='/download/'+n;a.click();await new Promise(r=>setTimeout(r,600))}return}dl.textContent='Zipping...';let r=await fetch('/download_selected',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({names})});let b=await r.blob();let a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='my_photos.zip';a.click();dl.textContent='Download Selected'};bar.append(sa,dl);res.appendChild(bar);window._m=(d.matched||[]);window.openLB=function(idx){let lb=document.getElementById('lb');if(!lb){lb=document.createElement('div');lb.id='lb';lb.style='position:fixed;inset:0;background:rgba(0,0,0,.95);z-index:9999;display:flex;flex-direction:column;align-items:center;justify-content:center;overflow:auto;padding:10px 0';lb.innerHTML='<div id=lbcount style=color:#fff;font-size:18px;margin:8px></div><img id=lbimg style=max-width:96%;max-height:50%;border-radius:12px><a id=lbdl><button style=background:#e8b34b;border:0;padding:14px 30px;font-size:19px;border-radius:12px;margin-top:12px>Download Original</button></a><img id=lbqr style=width:115px;background:#fff;border-radius:8px;margin-top:12px><div style=color:#fff;font-size:13px>Scan to view this pic</div><div style=margin:12px><button id=lbprev style=font-size:34px;padding:8px 26px;border-radius:12px;margin-right:10px>‹</button><button id=lbclose style=font-size:24px;padding:10px 22px;border-radius:12px;margin-right:10px>✕</button><button id=lbnext style=font-size:34px;padding:8px 26px;border-radius:12px>›</button></div>';document.body.appendChild(lb);document.getElementById('lbclose').onclick=()=>lb.style.display='none';document.getElementById('lbprev').onclick=()=>openLB(window._i-1);document.getElementById('lbnext').onclick=()=>openLB(window._i+1);let x0=0;lb.ontouchstart=e=>x0=e.touches[0].clientX;lb.ontouchend=e=>{let dx=e.changedTouches[0].clientX-x0;if(dx>50)openLB(window._i-1);if(dx<-50)openLB(window._i+1)}}window._i=(idx+window._m.length)%window._m.length;let nm=window._m[window._i].name;document.getElementById('lbimg').src='/thumb/'+nm;document.getElementById('lbdl').href='/download/'+nm;document.getElementById('lbqr').src='/qr/'+nm;document.getElementById('lbcount').textContent=(window._i+1)+' / '+window._m.length;lb.style.display='flex'};window._m.forEach((m,idx)=>{let c=document.createElement('label');c.style='display:inline-block;width:46%;margin:1%;vertical-align:top;text-align:center';let i=document.createElement('img');i.src='/thumb/'+m.name;i.style='width:100%;border-radius:10px';let cb=document.createElement('input');cb.type='checkbox';cb.className='sel';cb.value=m.name;cb.checked=true;cb.style='width:30px;height:30px;margin:8px';i.onclick=e=>{e.preventDefault();openLB(idx)};c.append(i,cb);res.appendChild(c)});let q=document.createElement('div');q.style='text-align:center;margin:20px 0';let qi=document.createElement('img');qi.src='/qr_find';qi.style='width:55%;background:#fff;border-radius:12px';let qt=document.createElement('div');qt.textContent='Scan to Find My Photos';qt.style='font-size:16px;margin-top:6px';q.append(qi,qt);res.appendChild(q);})</script><p>Upload selfie mo, hahanapin pics mo dito.</p><form method='POST' enctype='multipart/form-data'><input type='file' name='selfie' accept='image/*' capture='user'><br><br><button class='y'>Scan My Face</button><button type='button' class='c' onclick=\"location.href='/?mode=guest'\">Close</button></form></div>"

@app.route("/api/latest")
def api_latest():
    files=[p for p in BASE.rglob("*") if p.suffix.lower() in (".jpg",".jpeg",".png")]
    n=max(files,key=lambda p:p.stat().st_mtime) if files else None
    return {"count":len(files),"latest":n.stat().st_mtime if n else 0,"folder":n.parent.name if n else "","file":n.name if n else ""}

@app.route("/wired_status")
def wired_status_route():
    return wired_status() + "<br>" + "<br>".join([str(p) for p in get_watch_folders()])


# LOCAL_SELECTED_FEATURE_V2
LOCAL_INJECT = """
<style>
.thumbwrap{position:relative;display:block;overflow:hidden;border-radius:8px}
.checkbox{position:absolute;top:6px;right:6px;width:26px;height:26px;accent-color:#ffcc00;cursor:pointer;z-index:2}
.selected-img{outline:3px solid #ffcc00 !important}
.top{z-index:100 !important;position:sticky;top:0;background:#111}
.modal{z-index:200 !important}
#modal{z-index:200 !important}
#folderQRModal{z-index:210 !important}
#findModal{z-index:210 !important}
#localToolbar{position:relative;z-index:1;top:0;z-index:60;background:#1c1c1c;border-bottom:1px solid #333;padding:8px;display:flex;gap:6px;flex-wrap:wrap;align-items:center;color:#fff;font-family:sans-serif}
#localToolbar button{padding:8px 12px;border-radius:8px;background:#222;color:#fff;border:1px solid #333;cursor:pointer}
#localToolbar .yellow{background:#ffcc00;color:#000;font-weight:700}
</style>
<script>
(function(){
  var SELECTED = new Map();
  function updateCount(){
    var el=document.getElementById('localSelectedCount');
    if(el) el.innerText = SELECTED.size + ' selected';
  }
  function addToolbar(){
    if(document.getElementById('localToolbar')) return;
    var bar=document.createElement('div');
    bar.id='localToolbar';
    bar.innerHTML = '<span id="localSelectedCount">0 selected</span>'
      + '<button onclick="localSelectAll()">Select All</button>'
      + '<button onclick="localClear()">Clear</button>'
      + '<button class="yellow" onclick="localDownloadSelected()">Download Selected</button>'
      + '<button onclick="localShowSelectedQR()">QR ng Selected (1 QR)</button>'
      + '<button class="yellow" onclick="localFastFind()">Find My Photos Fast</button>'
      + '<input type="file" id="localSelfie" accept="image/*" capture="user" style="display:none">';
    var top=document.querySelector('.top');
    if(top){ top.appendChild(bar); }
    else { document.body.insertBefore(bar, document.body.firstChild); }
  }
  function addCheckboxes(){
    document.querySelectorAll('img').forEach(function(img){
      if(img.dataset.checkAdded) return;
      if(img.id==='folderQRImg' || img.id==='big' || img.id==='qr') return;
      var isThumb = img.classList.contains('thumb') || img.src.indexOf('/thumb')>-1 || img.src.indexOf('/photo')>-1;
      if(!isThumb) return;
      img.dataset.checkAdded='1';
      var wrap=document.createElement('span');
      wrap.className='thumbwrap';
      img.parentNode.insertBefore(wrap,img);
      wrap.appendChild(img);
      var cb=document.createElement('input');
      cb.type='checkbox'; cb.className='checkbox';
      cb.onclick=function(e){
        e.stopPropagation();
        if(cb.checked){ SELECTED.set(img.src,img); img.classList.add('selected-img'); }
        else { SELECTED.delete(img.src); img.classList.remove('selected-img'); }
        updateCount();
      };
      wrap.appendChild(cb);
    });
  }
  window.localSelectAll=function(){
    document.querySelectorAll('.checkbox').forEach(function(cb){ if(!cb.checked) cb.click(); });
  };
  window.localClear=function(){
    document.querySelectorAll('.checkbox:checked').forEach(function(cb){ cb.click(); });
  };
  window.localDownloadSelected=async function(){
 if(!SELECTED.size){alert('Check ka muna ng pics parr');return;}
 var names=[],folder='';
 SELECTED.forEach(function(img,src){ var p=src.split('/'); names.push(decodeURIComponent(p[p.length-1].split('?')[0])); var i=p.indexOf('thumb'); if(i>=0) folder=decodeURIComponent(p[i+1]); });
 if(!folder && typeof ACT!=='undefined') folder=ACT;
 var ans=prompt(names.length+' pics. Type P = Preview, F = Full size','P'); if(ans===null) return;
 var kind=(ans.trim().toUpperCase()=='F')?'full':'preview';
 if(names.length>=10){ var form=document.createElement('form'); form.method='POST'; form.action='/download_zip/'+encodeURIComponent(folder); var k=document.createElement('input'); k.type='hidden'; k.name='kind'; k.value=kind; form.appendChild(k); names.forEach(function(v){ var inp=document.createElement('input'); inp.type='hidden'; inp.name='sel'; inp.value=v; form.appendChild(inp); }); document.body.appendChild(form); form.submit(); return; }
 for(var j=0;j<names.length;j++){ var a=document.createElement('a'); a.href=(kind=='full'?'/download_full/':'/download/')+encodeURIComponent(folder)+'/'+encodeURIComponent(names[j]); a.download=names[j]; document.body.appendChild(a); a.click(); a.remove(); await new Promise(function(r){setTimeout(r,800);}); }
};
window.localShowSelectedQR=function(){
    if(!SELECTED.size){alert('Check ka muna ng pics');return;}
    var names=[];
    SELECTED.forEach(function(img,src){
      var parts=src.split('/');
      names.push(decodeURIComponent(parts[parts.length-1].split('?')[0]));
    });
    var folder='';
    if(typeof ACT !== 'undefined') folder=ACT;
    var url=location.origin+'/guest/'+encodeURIComponent(folder)+'?find='+encodeURIComponent(names.join(','));
    var modal=document.getElementById('folderQRModal');
    var img=document.getElementById('folderQRImg');
    var link=document.getElementById('folderQRLink');
    if(modal && img){
      img.src='https://api.qrserver.com/v1/create-qr-code/?size=400x400&data='+encodeURIComponent(url);
      if(link) link.innerText='1 QR Selected Pics: '+url;
      modal.classList.add('show');
    }else{
      alert('1 QR link: '+url);
    }
  };

  window.localFastFind=function(){
    var input=document.getElementById('localSelfie');
    input.onchange=async function(){
      if(!input.files[0]) return;
      var folder='';
      var m=location.pathname.match(/\/guest\/([^\/]+)/);
      if(m) folder=decodeURIComponent(m[1]);
      else if(typeof ACT!=='undefined') folder=ACT;
      if(!folder){alert('Open mo muna guest gallery');return;}
      alert('Scanning selfie, compare sa faces.json...');
      var fd=new FormData();
      fd.append('selfie',input.files[0]);
      try{
        var res=await fetch('/api/find/'+encodeURIComponent(folder),{method:'POST',body:fd});
        var data=await res.json();
        if(data.error){alert(data.error);return;}
        if(!data.matched.length){alert('Walang matched pic');return;}
        var names=data.matched.map(function(x){return x.name;}).join(',');
        location.href='/guest/'+encodeURIComponent(folder)+'?find='+encodeURIComponent(names);
      }catch(e){alert('Error: '+e.message);}
    };
    input.click();
  };
  document.addEventListener('DOMContentLoaded',function(){
    addToolbar(); addCheckboxes();
    setInterval(addCheckboxes,2000);
  });
})();
</script>
"""

@app.after_request
def inject_local_selected(response):
    try:
        if response.content_type and 'text/html' in response.content_type:
            html = response.get_data(as_text=True)
            if '</body>' in html and 'localToolbar' not in html:
                html = html.replace('</body>', LOCAL_INJECT + '</body>')
                response.set_data(html)
    except Exception as e:
        print('INJECT_ERROR', e)
    return response



# FAST_FIND_ENDPOINT
@app.route('/api/find/<folder>', methods=['POST'])
def api_find(folder):
    import cv2, json, os
    import numpy as np
    from flask import request, jsonify
    if 'selfie' not in request.files:
        return jsonify(error='walang selfie'),400
    data=request.files['selfie'].read()
    img=cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR)
    if img is None:
        return jsonify(error='hindi mabasa selfie'),400
    h,w=img.shape[:2]
    scale=800/max(h,w) if max(h,w)>800 else 1
    if scale<1:
        img=cv2.resize(img,(int(w*scale),int(h*scale)))
    detector=cv2.FaceDetectorYN.create("models/yunet.onnx","",(img.shape[1],img.shape[0]),0.6,0.3,5000)
    recognizer=cv2.FaceRecognizerSF.create("models/sface.onnx","")
    _,faces=detector.detect(img)
    if faces is None or len(faces)==0:
        return jsonify(error='walang face sa selfie',matched=[]),200
    # Pinakamalaking face sa selfie
    face=max(faces,key=lambda f:f[2]*f[3])
    aligned=recognizer.alignCrop(img,face)
    selfie_feat=recognizer.feature(aligned)[0]
    selfie_feat=selfie_feat/np.linalg.norm(selfie_feat)
    if folder=="ALL":
        db={}
        for fld in os.listdir("photos"):
            fp=os.path.join("photos",fld,"faces.json")
            if os.path.exists(fp):
                for k,v in json.load(open(fp)).items(): db[fld+"/"+k]=v
    else:
        faces_path=os.path.join("photos",folder,"faces.json")
        if not os.path.exists(faces_path):
            return jsonify(error='wala pang faces.json, pre-scan muna admin',matched=[]),200
        db=json.load(open(faces_path))
    matched=[]
    for name,embs in db.items():
        best=0
        for emb in embs:
            e=np.array(emb,dtype=np.float32)
            score=float(np.dot(selfie_feat,e/np.linalg.norm(e)))
            best=max(best,score)
        if best>=0.363:
            matched.append({"name":name,"score":round(best,3)})
    matched.sort(key=lambda x:-x["score"])
    return jsonify(matched=matched,count=len(matched))



def _vals_to_list(vals):
    if isinstance(vals, dict):
        keys = ["brightness","contrast","lights","shadows","temp","tint","saturation","sharpness","glow","bw","exposure","hue","vibrance"]
        return [float(vals.get(k, 0) or 0) for k in keys]
    v = [float(x) for x in vals]
    return (v + [0]*10)[:10]

def apply_preset_to(src, pr, unique=True):
    from PIL import Image
    src = pathlib.Path(src)
    vals = PRESETS.get(pr) if isinstance(pr, str) else pr
    if vals is None and isinstance(pr, str):
        for _cf in ('photos/custom_presets.json','custom_presets.json','presets.json'):
            try:
                _d=json.load(open(_cf))
                if pr in _d: vals=_d[pr]; break
            except Exception: pass
    if isinstance(vals, dict): vals=vals.get('values') or vals.get('vals')
    vals = _vals_to_list(vals)
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    out_im = apply_adjust(im, vals)
    base = globals().get("BASE", pathlib.Path("photos"))
    edited_dir = pathlib.Path(base) / "Edited"
    edited_dir.mkdir(parents=True, exist_ok=True)
    label = pr if isinstance(pr, str) else "custom"
    out = edited_dir / (src.stem + "_" + label + ".jpg")
    if unique:
        i = 1
        orig = out
        while out.exists():
            out = edited_dir / (orig.stem + "_" + str(i) + ".jpg")
            i += 1
    out_im.save(out, "JPEG", quality=92)
    print("AUTO EDIT OK", src.name, "->", out, flush=True)
    try:
        drive_upload_async([out], 'Edited')
        print('AUTO EDIT DRIVE QUEUED', out.name, flush=True)
    except Exception as e:
        print('AUTO EDIT DRIVE ERR', e, flush=True)
    return out

def auto_edit_new(x, folder, name):
    try:
        import json
        base = globals().get("BASE", pathlib.Path("photos"))
        cfg_file = pathlib.Path(base) / "auto_edit.json"
        cfg = json.loads(cfg_file.read_text()) if cfg_file.exists() else {}
        print("AUTO EDIT CFG", cfg, flush=True)
        if not cfg.get("enabled", cfg.get("on")):
            print("AUTO EDIT OFF", flush=True)
            return None
        preset = cfg.get("preset", "original")
        candidates = [pathlib.Path(folder) / name, pathlib.Path(x) if x else None, pathlib.Path(base) / folder / name, pathlib.Path(base) / name]
        src = next((c for c in candidates if c and c.exists()), None)
        if not src:
            print("AUTO EDIT FAIL source not found", candidates, flush=True)
            return None
        return apply_preset_to(src, preset, unique=True)
    except Exception as e:
        import traceback
        print("AUTO EDIT FAIL", repr(e), flush=True)
        traceback.print_exc()
        return None



@app.route("/qr_find")
def qr_find():
    import qrcode
    img=qrcode.make(request.host_url.rstrip("/")+"/find")
    buf=io.BytesIO(); img.save(buf,format="PNG"); buf.seek(0)
    return send_file(buf,mimetype="image/png")
@app.route("/download_selected",methods=["POST"])
def download_selected():
    import zipfile
    names=(request.get_json(silent=True) or {}).get("names",[])
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_STORED) as z:
        for n in names:
            fp=os.path.normpath(os.path.join("photos",n))
            if fp.startswith("photos"+os.sep) and os.path.isfile(fp):
                z.write(fp,os.path.basename(fp))
    buf.seek(0)
    return send_file(buf,mimetype="application/zip",as_attachment=True,download_name="my_photos.zip")

@app.route('/delete_preset',methods=['POST'])
def delete_preset():
    name=request.form.get('name',''); back=request.form.get('back','/')
    try: data=json.load(open('presets.json'))
    except: data={}
    if name in data:
        del data[name]; json.dump(data,open('presets.json','w'),indent=2); msg='🗑 Deleted: '+name
    else:
        msg='Built-in preset yan parr, hindi mabubura'
    return f"""<meta name='viewport' content='width=device-width,initial-scale=1'><body style='background:#111;color:#fff;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0'><div style='background:#222;padding:26px 34px;border-radius:16px;text-align:center;font-size:20px'>{msg}</div><script>setTimeout(()=>location.href='{back}',1300)</script></body>"""



@app.route("/api/uploaded")
def api_uploaded():
    from flask import jsonify
    return jsonify(sorted(load_uploaded()))

# === TEMPLATES ===
TPL_DIR="templates_custom"; os.makedirs(TPL_DIR,exist_ok=True)
TPL_BUILTIN={"white":("Minimal White",(255,255,255),(40,40,40)),"gold":("Elegant Gold",(212,175,55),(60,45,0)),"birthday":("Birthday Pop",(255,64,129),(255,255,255)),"corporate":("Corporate Clean",(25,55,95),(255,255,255))}
def tpl_list(): return sorted(f for f in os.listdir(TPL_DIR) if f.lower().endswith(".png"))
def tpl_font(sz):
    from PIL import ImageFont
    for p in ["/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans-Bold.ttf","/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
        try: return ImageFont.truetype(p,sz)
        except: pass
    return ImageFont.load_default()
def tpl_apply(im,key,text):
    from PIL import ImageDraw
    im=im.convert("RGBA"); W,H=im.size
    if key.startswith("custom:"):
        ov=Image.open(os.path.join(TPL_DIR,os.path.basename(key[7:]))).convert("RGBA").resize((W,H))
        im.alpha_composite(ov); return im.convert("RGB")
    name,band,fg=TPL_BUILTIN.get(key,TPL_BUILTIN["white"])
    bh=max(60,int(H*0.11)); bw=max(10,int(min(W,H)*0.02))
    d=ImageDraw.Draw(im)
    d.rectangle([0,H-bh,W,H],fill=band+(255,))
    for i in range(bw): d.rectangle([i,i,W-1-i,H-1-i],outline=band+(255,))
    t=(text or name).strip()
    if t:
        fs=max(24,int(bh*0.42)); f=tpl_font(fs)
        while d.textlength(t,font=f)>W*0.92 and fs>14: fs-=4; f=tpl_font(fs)
        d.text(((W-d.textlength(t,font=f))/2,H-bh+(bh-fs)//2-2),t,font=f,fill=fg+(255,))
    return im.convert("RGB")
@app.route("/tpl/<folder>/<fname>",methods=["GET","POST"])
def tpl_page(folder,fname):
    if request.method=="POST":
        try:
            key=request.form.get("tpl","white"); text=request.form.get("text","")
            im=tpl_apply(load_full(folder,fname),key,text)
            tag="TPL-"+key.replace("custom:","").rsplit(".",1)[0]
            return saved_page("Template Saved",save_edited(im,fname,tag))
        except Exception as e: return str(e)
    opts="".join(f"<label style='display:block;padding:10px;border:1px solid #555;border-radius:10px;font-size:14px'><input type=radio name=tpl value='{k}' {'checked' if k=='white' else ''}> {tpl_cfg(k)['name']}<br><small style='color:#aaa'>{tpl_cfg(k)['cat']}</small> <a href='/tpl_edit/{k}?folder={folder}&fname={fname}' style='float:right;text-decoration:none'>✏️</a></label>" for k,v in TPL_BUILTIN.items())
    opts+="".join(f"<label style='display:block;padding:10px;border:1px solid #555;border-radius:10px;font-size:14px'><input type=radio name=tpl value='custom:{c}'> 🖼 {c} <a href='/tpl_del/{c}?folder={folder}&fname={urllib.parse.quote(fname)}' style='color:#f66;float:right'>delete</a></label>" for c in tpl_list())
    return f"""<meta name='viewport' content='width=device-width,initial-scale=1'><body style='background:#111;color:#fff;font-family:sans-serif;padding:16px;max-width:640px;margin:auto'><h2>🎨 Templates</h2><img id='prev' src='/photo/{folder}/{urllib.parse.quote(fname)}' style='width:100%;max-height:38vh;object-fit:contain;background:#000;border-radius:12px'><form method=post><div style='display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px'>{opts}</div><input name=text placeholder='Event name / date (optional)' style='width:100%;padding:14px;border-radius:10px;margin:10px 0;box-sizing:border-box'><button style='width:100%;padding:16px;font-size:18px;border-radius:12px'>Apply Template</button></form><hr><h3>Upload Custom Template</h3><p style='color:#aaa'>PNG na may transparent center, same aspect ng photo. I-stretch to fit.</p><form method=post action='/tpl_upload' enctype='multipart/form-data'><input type=hidden name=folder value='{folder}'><input type=hidden name=fname value='{fname}'><input type=file name=file accept='.png' required style='width:100%;padding:12px'><button style='width:100%;padding:14px;border-radius:12px'>Upload Template</button></form><script>let pv=document.getElementById('prev'),tm;function upd(){{let t=document.querySelector('input[name=tpl]:checked');let x=document.querySelector('input[name=text]');pv.src='/tpl_preview/'+location.pathname.split('/').slice(2).join('/')+'?tpl='+encodeURIComponent(t?t.value:'white')+'&text='+encodeURIComponent(x?x.value:'')+'&_='+Date.now();}}document.querySelectorAll('input[name=tpl]').forEach(r=>r.onchange=upd);let tx=document.querySelector('input[name=text]');if(tx)tx.oninput=()=>{{clearTimeout(tm);tm=setTimeout(upd,500);}};upd();</script></body>"""
@app.route("/tpl_preview/<folder>/<fname>")
def tpl_preview(folder,fname):
    import io
    im=tpl_apply(load_full(folder,fname),request.args.get("tpl","white"),request.args.get("text",""))
    im.thumbnail((800,800)); b=io.BytesIO(); im.save(b,"JPEG",quality=82); b.seek(0)
    return send_file(b,mimetype="image/jpeg")
@app.route("/tpl_upload",methods=["POST"])
def tpl_upload():
    f=request.files.get("file"); folder=request.form.get("folder",""); fname=request.form.get("fname","")
    if f and f.filename.lower().endswith(".png"):
        name="".join(c if c.isalnum() or c in "._-" else "_" for c in os.path.basename(f.filename))
        f.save(os.path.join(TPL_DIR,name))
    return f"<meta http-equiv='refresh' content='0;url=/tpl/{folder}/{urllib.parse.quote(fname)}'>"
@app.route("/tpl_del/<name>")
def tpl_del(name):
    p=os.path.join(TPL_DIR,os.path.basename(name))
    if os.path.exists(p): os.remove(p)
    return f"<meta http-equiv='refresh' content='0;url=/tpl/{request.args.get('folder','')}/{urllib.parse.quote(request.args.get('fname',''))}'>"

# === TEMPLATES V2 ===
import json as _json
TPL_CFG_FILE="tpl_config.json"
TPL_PRESETS={
"white":("Minimal White","Basic","#ffffff","#282828","#cccccc"),
"corporate":("Corporate Clean","Basic","#19375f","#ffffff","#f2b705"),
"gold":("Elegant Gold","Wedding","#d4af37","#3c2d00","#fff3c4"),
"ivory":("Ivory Rose","Wedding","#f7ead9","#7a4a3a","#d99a8c"),
"sage":("Sage Wedding","Wedding","#8fa998","#ffffff","#e8f0e9"),
"birthday":("Birthday Pop","Birthday","#ff4081","#ffffff","#ffd740"),
"pastel":("Pastel Party","Birthday","#f8bbd0","#6a1b4d","#81d4fa"),
"neon":("Neon Night","Birthday","#1a1a2e","#00e5ff","#ff4081"),
"debut_blush":("Debut Blush","Debut","#f4c2c2","#7b2d43","#ffffff"),
"debut_royal":("Debut Royal","Debut","#4a235a","#f9e79f","#d4af37"),
"christ_sky":("Christening Sky","Christening","#aed6f1","#1b4f72","#ffffff"),
"christ_cream":("Christening Cream","Christening","#fef9e7","#7d6608","#f5cba7"),
}
TPL_BUILTIN={k:(v[0],(0,0,0),(0,0,0)) for k,v in TPL_PRESETS.items()}
def _hex(c):
    c=c.lstrip("#"); return tuple(int(c[i:i+2],16) for i in (0,2,4))
def tpl_cfg_all():
    try: return _json.load(open(TPL_CFG_FILE))
    except: return {}
def tpl_cfg(key):
    p=TPL_PRESETS.get(key,TPL_PRESETS["white"])
    d={"name":p[0],"cat":p[1],"band":p[2],"fg":p[3],"accent":p[4],"band_h":11,"border":2}
    d.update(tpl_cfg_all().get(key,{})); return d
def tpl_apply(im,key,text):
    from PIL import ImageDraw
    im=im.convert("RGBA"); W,H=im.size
    if key.startswith("custom:"):
        ov=Image.open(os.path.join(TPL_DIR,os.path.basename(key[7:]))).convert("RGBA").resize((W,H))
        im.alpha_composite(ov); return im.convert("RGB")
    c=tpl_cfg(key); band=_hex(c["band"]); fg=_hex(c["fg"]); acc=_hex(c["accent"])
    bh=max(50,int(H*float(c["band_h"])/100)); bw=max(4,int(min(W,H)*float(c["border"])/100))
    d=ImageDraw.Draw(im)
    d.rectangle([0,H-bh,W,H],fill=band+(255,))
    d.rectangle([0,H-bh,W,H-bh+max(4,bh//12)],fill=acc+(255,))
    for i in range(bw): d.rectangle([i,i,W-1-i,H-1-i],outline=band+(255,))
    for i in range(max(2,bw//3)): d.rectangle([bw+i,bw+i,W-1-bw-i,H-1-bw-i],outline=acc+(255,))
    t=(text or c["name"]).strip()
    if t:
        fs=max(24,int(bh*0.42)); f=tpl_font(fs)
        while d.textlength(t,font=f)>W*0.92 and fs>14: fs-=4; f=tpl_font(fs)
        d.text(((W-d.textlength(t,font=f))/2,H-bh+(bh-fs)//2),t,font=f,fill=fg+(255,))
    return im.convert("RGB")
@app.route("/tpl_edit/<key>",methods=["GET","POST"])
def tpl_edit(key):
    folder=request.args.get("folder",""); fname=request.args.get("fname","")
    back="/tpl/"+folder+"/"+urllib.parse.quote(fname)
    if request.method=="POST":
        allc=tpl_cfg_all()
        if request.form.get("reset"): allc.pop(key,None)
        else: allc[key]={k:request.form.get(k) for k in ["name","band","fg","accent","band_h","border"]}
        _json.dump(allc,open(TPL_CFG_FILE,"w")); return "<meta http-equiv='refresh' content='0;url="+back+"'>"
    c=tpl_cfg(key)
    def row(label,field,typ="text",extra=""):
        return "<label style='display:block;margin:12px 0'>"+label+"<input type="+typ+" name="+field+" value='"+str(c[field])+"' "+extra+" style='width:100%;padding:12px;border-radius:10px;box-sizing:border-box'></label>"
    return ("<meta name='viewport' content='width=device-width,initial-scale=1'><body style='background:#111;color:#fff;font-family:sans-serif;padding:16px;max-width:520px;margin:auto'><h2>✏️ Edit "+c["name"]+"</h2><form method=post>"
    +row("Name","name")+row("Band color","band","color")+row("Text color","fg","color")+row("Accent color","accent","color")
    +row("Band height %","band_h","number","min=5 max=25")+row("Border %","border","number","min=0 max=6 step=0.5")
    +"<button style='width:100%;padding:16px;border-radius:12px;font-size:17px'>Save Template</button></form>"
    +"<form method=post><button name=reset value=1 style='width:100%;padding:13px;border-radius:12px;margin-top:10px'>Reset to Default</button></form>"
    +"<p><a href='"+back+"' style='color:#8cf'>← Back</a></p></body>")

# === AUTO TEMPLATE ===
import json as _aj, threading as _th, time as _tm
AUTO_CFG="auto_tpl.json"; AUTO_DONE="auto_tpl_done.json"
def auto_cfg():
    try: return _aj.load(open(AUTO_CFG))
    except: return {"enabled":0,"key":"gold","text":""}
def auto_done():
    try: return set(_aj.load(open(AUTO_DONE)))
    except: return set()
def auto_scan(mark_only=False):
    cfg=auto_cfg(); done=auto_done(); changed=False
    for root,dirs,files in os.walk("."):
        dirs[:]=[d for d in dirs if d not in (TPL_DIR,"__pycache__") and not d.startswith(".")]
        if root.count(os.sep)>3: dirs[:]=[]
        for fn in files:
            if not fn.lower().endswith((".jpg",".jpeg")) or "_tpl." in fn: continue
            p=os.path.join(root,fn)
            if p in done: continue
            if not mark_only and cfg.get("enabled"):
                try:
                    if os.path.basename(os.path.dirname(p))!="Edited": continue
                    out=os.path.splitext(p)[0]+"_tpl.jpg"
                    tpl_apply(Image.open(p),cfg.get("key","gold"),cfg.get("text","")).save(out,quality=92)
                    print("AUTO_TPL",out,flush=True)
                except Exception as e: print("AUTO_TPL_ERR",p,e,flush=True)
            done.add(p); changed=True
    if changed: _aj.dump(sorted(done),open(AUTO_DONE,"w"))
def auto_worker():
    while True:
        try:
            if auto_cfg().get("enabled"): auto_scan()
        except Exception as e: print("AUTO_ERR",e,flush=True)
        _tm.sleep(8)
_th.Thread(target=auto_worker,daemon=True).start()
@app.route("/auto_tpl",methods=["GET","POST"])
def auto_tpl():
    cfg=auto_cfg()
    if request.method=="POST":
        was=cfg.get("enabled")
        cfg["enabled"]=int(request.form.get("enabled",1))
        if request.form.get("key"): cfg["key"]=request.form["key"]
        cfg["text"]=request.form.get("text",cfg.get("text",""))
        _aj.dump(cfg,open(AUTO_CFG,"w"))
        if cfg["enabled"] and not was: auto_scan(mark_only=True)
    tpls=[[k,tpl_cfg(k)["name"],tpl_cfg(k)["cat"]] for k in TPL_PRESETS]
    try:
        for fn in sorted(os.listdir(TPL_DIR)): tpls.append(["custom:"+fn,fn,"Custom"])
    except: pass
    return {"enabled":cfg.get("enabled",0),"key":cfg.get("key","gold"),"text":cfg.get("text",""),"templates":tpls}

# === EDITED/TPL DRIVE RETRY ===
def edited_drive_worker():
    import time as _t
    while True:
        try:
            up=load_uploaded(); cands=[]
            ed=BASE/"Edited"
            if ed.exists(): cands+=list(ed.iterdir())
            for p in cands:
                if not p.is_file() or p.suffix.lower() not in (".jpg",".jpeg",".png",".webp"): continue
                if p.name.startswith("."): continue
                key=f"{p.parent.name}/{p.name}"
                if key in up: continue
                if _t.time()-p.stat().st_mtime<5: continue
                print("RETRY DRIVE",key,flush=True)
                if drive_upload_one(p,p.parent.name):
                    up=load_uploaded(); up.add(key); save_uploaded(up)
                    print("RETRY DRIVE OK",key,flush=True)
                else:
                    print("RETRY DRIVE FAIL",key,flush=True)
        except Exception as e:
            print("RETRY DRIVE ERR",e,flush=True)
        _t.sleep(15)
import threading as _th2
_th2.Thread(target=edited_drive_worker,daemon=True).start()

def face_index_worker():
    import glob as _g, cv2
    det=cv2.FaceDetectorYN.create("models/yunet.onnx","",(320,320))
    rec=cv2.FaceRecognizerSF.create("models/sface.onnx","")
    while True:
        try:
            for folder in _g.glob("photos/*/"):
                fj=os.path.join(folder,"faces.json")
                try: db=json.load(open(fj))
                except: db={}
                if not isinstance(db,dict): db={}
                files=[os.path.basename(p) for p in _g.glob(folder+"*.jp*g") if "_tpl" not in p]
                for k in list(db):
                    if k not in files: del db[k]
                for name in files:
                    if name in db: continue
                    try:
                        img=cv2.imread(os.path.join(folder,name))
                        if img is None: continue
                        h,w=img.shape[:2]; sc=1280/max(h,w) if max(h,w)>1280 else 1
                        if sc<1: img=cv2.resize(img,(int(w*sc),int(h*sc)))
                        det.setInputSize((img.shape[1],img.shape[0]))
                        _,faces=det.detect(img); embs=[]
                        if faces is not None:
                            for face in faces:
                                f=rec.feature(rec.alignCrop(img,face))[0]
                                embs.append([float(x) for x in f])
                        db[name]=embs
                        json.dump(db,open(fj+".tmp","w")); os.replace(fj+".tmp",fj)
                        print("FACE INDEX",folder,name,len(embs),"faces",flush=True)
                    except Exception as e:
                        db[name]=[]
                        json.dump(db,open(fj+".tmp","w")); os.replace(fj+".tmp",fj)
                        print("FACE SKIP",name,e,flush=True)
        except Exception as e: print("FACE INDEX ERR",e,flush=True)
        time.sleep(10)
threading.Thread(target=face_index_worker,daemon=True).start()
if __name__ == "__main__":
    print("MY FOTO STUDIO v2 - AutoRefresh20s + GuestFindMyPhotos + Wired Ready! http://127.0.0.1:5000")
    app.run(host="0.0.0.0", port=5000, debug=False)
