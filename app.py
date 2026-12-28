from datetime import datetime
import json
import os
from flask import (
    Flask,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from pyproj import Transformer

app = Flask(__name__, static_folder="static", template_folder="templates")

# Konfigurasi keamanan & environment
app.secret_key = os.getenv("SECRET_KEY", "bgp_seismik_secret_key_2026_xyz")
DEFAULT_PASSWORD = "2dlamturo"
PROJECT_PASSWORD = os.getenv("ADMIN_PASSWORD", DEFAULT_PASSWORD).strip()

IS_VERCEL = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
PICK_FILE = (
    os.path.join("/tmp", "survey_picks.geojson")
    if IS_VERCEL
    else os.path.join("static", "survey_picks.geojson")
)

# Transformer Koordinat: WGS84 (EPSG:4326) <-> UTM Zone 49S (EPSG:32749)
transformer_to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32749", always_xy=True)
transformer_to_wgs = Transformer.from_crs("EPSG:32749", "EPSG:4326", always_xy=True)

STATIC_CACHE_EXTS = (".geojson", ".gz", ".js", ".css", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".woff2")


def _is_valid_password(input_pass: str) -> bool:
    cleaned = (input_pass or "").strip()
    if not cleaned:
        return False
    return cleaned in {PROJECT_PASSWORD, DEFAULT_PASSWORD}


def _require_login():
    if not session.get("logged_in"):
        return redirect(url_for("login"))
    return None


def _load_picks_geojson() -> dict:
    if not os.path.exists(PICK_FILE):
        return {"type": "FeatureCollection", "features": []}
    try:
        with open(PICK_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("features"), list):
            return data
    except Exception:
        pass
    return {"type": "FeatureCollection", "features": []}


# ==========================================
# ROUTE AKSES & AUTHENTICATION
# ==========================================


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        input_pass = request.form.get("password", "")
        if _is_valid_password(input_pass):
            session["logged_in"] = True
            return redirect(url_for("index"))
        error = "Password salah! Silakan periksa kembali."
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.pop("logged_in", None)
    return redirect(url_for("login"))


@app.route("/")
def index():
    guard = _require_login()
    if guard:
        return guard
    return render_template("index.html")


@app.route("/api/verify-phone", methods=["POST"])
def verify_phone():
    data = request.get_json(silent=True) or {}
    input_pass = str(data.get("password") or data.get("phone") or "")
    if _is_valid_password(input_pass):
        session["logged_in"] = True
        return jsonify({"status": "success", "message": "Akses diterima"}), 200
    return jsonify({"status": "error", "message": "Password salah atau akses ditolak"}), 401


# ==========================================
# ROUTE API SURVEI & KOORDINAT
# ==========================================


@app.route("/api/convert-coords", methods=["POST"])
def convert_coords():
    data = request.get_json(silent=True) or {}
    easting = data.get("easting")
    northing = data.get("northing")

    if easting is None or northing is None:
        return jsonify({"status": "error", "message": "Easting dan Northing wajib diisi"}), 400

    try:
        lng, lat = transformer_to_wgs.transform(float(easting), float(northing))
        return jsonify(
            {
                "status": "success",
                "zone": "UTM 49S",
                "easting": float(easting),
                "northing": float(northing),
                "longitude": round(lng, 7),
                "latitude": round(lat, 7),
            }
        ), 200
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/api/pick-point", methods=["POST"])
def save_pick_point():
    data = request.get_json(silent=True) or {}
    point_name = str(data.get("name", "UNNAMED")).strip()
    block_name = str(data.get("block", "East_Block")).strip()
    lat = data.get("lat")
    lng = data.get("lng")
    alt = data.get("alt", 0)

    if lat is None or lng is None:
        return jsonify({"status": "error", "message": "Koordinat GPS tidak valid"}), 400

    try:
        easting, northing = transformer_to_utm.transform(float(lng), float(lat))
        lat_fmt = round(float(lat), 7)
        lng_fmt = round(float(lng), 7)
        alt_fmt = round(float(alt), 3)
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        new_feature = {
            "type": "Feature",
            "properties": {
                "Point_Name": point_name,
                "Block": block_name,
                "Date_Time": timestamp,
                "Elevation": alt_fmt,
                "Latitude": lat_fmt,
                "Longitude": lng_fmt,
                "Easting_UTM49S": round(easting, 3),
                "Northing_UTM49S": round(northing, 3),
                "Zone": "UTM 49S",
            },
            "geometry": {
                "type": "Point",
                "coordinates": [lng_fmt, lat_fmt, alt_fmt],
            },
        }

        geojson_data = _load_picks_geojson()
        geojson_data["features"].append(new_feature)

        parent_dir = os.path.dirname(PICK_FILE)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        with open(PICK_FILE, "w", encoding="utf-8") as f:
            json.dump(geojson_data, f, indent=2)

        return jsonify(
            {
                "status": "success",
                "message": f"Point '{point_name}' ({block_name}) tersimpan!",
                "feature": new_feature,
            }
        ), 200
    except Exception as exc:
        return jsonify({"status": "error", "message": f"Gagal memproses data: {exc}"}), 500


@app.route("/api/get-picks", methods=["GET"])
def get_picks():
    return jsonify(_load_picks_geojson()), 200


@app.route("/static/<path:filename>")
def serve_static(filename):
    response = make_response(send_from_directory(app.static_folder, filename))
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    response.headers["Accept-Ranges"] = "bytes"
    if filename.lower().endswith(STATIC_CACHE_EXTS):
        response.headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    return response


# ==========================================
# ROUTE HALAMAN KHUSUS PROGRESS
# ==========================================


@app.route("/topo")
def halaman_topo():
    guard = _require_login()
    return guard or render_template("topo.html")


@app.route("/drilling")
def halaman_drilling():
    guard = _require_login()
    return guard or render_template("drilling.html")


@app.route("/recording")
def halaman_recording():
    guard = _require_login()
    return guard or render_template("recording.html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)