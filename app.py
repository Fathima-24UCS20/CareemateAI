from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
import os
from PyPDF2 import PdfReader
import spacy

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "careermate.db")

app = Flask(__name__)
app.config['SECRET_KEY'] = "change_this_to_a_random_secret_in_prod"
app.config['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{DB_PATH}"
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"

# Try load spacy model once (optional)
try:
    nlp = spacy.load("en_core_web_sm")
except Exception:
    nlp = None

# ---------- Models ----------
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(180), unique=True, nullable=False)
    name = db.Column(db.String(120))
    password_hash = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Analysis(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    uploaded_filename = db.Column(db.String(250))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    extracted_skills = db.Column(db.Text)  # comma separated
    messages_json = db.Column(db.Text)  # JSON string of chat-style explanation


# ---------- Login loader ----------
@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ---------- Simple skill list (expand as needed) ----------
SKILL_KEYWORDS = [
    "python", "java", "c++", "sql", "html", "css", "javascript",
    "react", "node", "excel", "power bi", "machine learning",
    "data analysis", "communication", "teamwork", "django", "flask"
]

# ---------- Helpers ----------
def extract_text_from_file(file_stream, filename):
    """Try to extract text from PDF, fallback to plain decode."""
    lower = filename.lower()
    try:
        if lower.endswith(".pdf"):
            reader = PdfReader(file_stream)
            text = ""
            for p in reader.pages:
                page_text = p.extract_text()
                if page_text:
                    text += page_text + "\n"
            return text
        else:
            # treat as text
            file_stream.seek(0)
            return file_stream.read().decode("utf-8", errors="ignore")
    except Exception:
        try:
            file_stream.seek(0)
            return file_stream.read().decode("utf-8", errors="ignore")
        except Exception:
            return ""

def analyze_text_for_skills(text):
    found = set()
    t = text.lower()
    for kw in SKILL_KEYWORDS:
        if kw in t:
            found.add(kw)
    # spaCy fallback: pick up nouns/proper nouns as additional hints
    extra = []
    if nlp:
        doc = nlp(text)
        for ent in doc.ents:
            if ent.label_ in ("ORG","PERSON","PRODUCT","NORP"):
                extra.append(ent.text)
    return sorted(found), extra

def build_chat_explanation(skills, extras):
    """Return a list of chat messages (role,msg) explaining results (simple rule-based)"""
    messages = []
    messages.append(("system", "Here is a friendly analysis of the uploaded resume."))
    if not skills and not extras:
        messages.append(("assistant", "I couldn't find clear skill keywords in the document. Try a more detailed resume or include technical skill headings."))
    else:
        messages.append(("assistant", "I scanned the resume and found the following skills:"))
        if skills:
            messages.append(("assistant", ", ".join(skills)))
        if extras:
            messages.append(("assistant", f"Other detected entities / organizations: {', '.join(extras[:8])}"))
        # simple recommendations
        recs = []
        if "python" in skills or "machine learning" in skills or "data analysis" in skills:
            recs.append("Consider roles: Data Analyst, ML Engineer, Data Scientist.")
        if "react" in skills or "javascript" in skills:
            recs.append("Consider roles: Frontend Developer, Fullstack Developer.")
        if not recs:
            recs.append("Consider highlighting measurable outcomes (projects, metrics) and listing tools explicitly.")
        messages.append(("assistant", "Recommendations:"))
        for r in recs:
            messages.append(("assistant", r))
    return messages

# ---------- Routes ----------
@app.route("/")
def home():
    return render_template("home.html")

# Auth routes
@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        name = request.form.get("name")
        email = request.form.get("email")
        password = request.form.get("password")
        if User.query.filter_by(email=email).first():
            flash("Email already registered", "warning")
            return redirect(url_for("signup"))
        u = User(name=name, email=email)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        login_user(u)
        return redirect(url_for("dashboard"))
    return render_template("signup.html")

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email")
        password = request.form.get("password")
        u = User.query.filter_by(email=email).first()
        if u and u.check_password(password):
            login_user(u)
            return redirect(url_for("dashboard"))
        flash("Invalid credentials","danger")
        return redirect(url_for("login"))
    return render_template("login.html")

@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("home"))

@app.route("/dashboard")
@login_required
def dashboard():
    analyses = Analysis.query.filter_by(user_id=current_user.id).order_by(Analysis.created_at.desc()).all()
    return render_template("dashboard.html", analyses=analyses)

@app.route("/resume")
@login_required
def resume_page():
    return render_template("resume_upload.html")

@app.route("/analyze", methods=["POST"])
@login_required
def analyze():
    file = request.files.get("resume")
    if not file:
        flash("Please upload a resume file.", "warning")
        return redirect(url_for("resume_page"))

    filename = file.filename
    text = extract_text_from_file(file.stream, filename)

    skills, extras = analyze_text_for_skills(text)
    messages = build_chat_explanation(skills, extras)

    # Save analysis
    import json
    ana = Analysis(user_id=current_user.id,
                   uploaded_filename=filename,
                   extracted_skills=",".join(skills),
                   messages_json=json.dumps(messages))
    db.session.add(ana)
    db.session.commit()

    return render_template("result_chat.html", skills=skills, messages=messages, analysis=ana)

# Career Path static version
CAREER_MAP = {
    "python": ["Data Analyst", "Machine Learning Engineer"],
    "react": ["Frontend Developer", "Fullstack Developer"],
    "sql": ["Data Analyst", "Database Engineer"],
    "default": ["Software Engineer", "Business Analyst"]
}

@app.route("/career")
@login_required
def career_path_page():
    # simple form: read skills from last analysis
    last = Analysis.query.filter_by(user_id=current_user.id).order_by(Analysis.created_at.desc()).first()
    suggested = []
    if last and last.extracted_skills:
        for s in last.extracted_skills.split(","):
            s = s.strip()
            if s in CAREER_MAP:
                suggested += CAREER_MAP[s]
    if not suggested:
        suggested = CAREER_MAP["default"]
    return render_template("career_path.html", suggested=suggested)

# AI Mentor (chat UI) - simple rule-based bot, prepared to plug OpenAI later
@app.route("/mentor")
@login_required
def mentor_page():
    return render_template("mentor.html")

@app.route("/mentor_api", methods=["POST"])
@login_required
def mentor_api():
    """Simple rule-based answers for demo. Replace with OpenAI call when available."""
    data = request.json or {}
    user_msg = data.get("message","").lower()
    reply = "I'm here to help — can you tell me more about your goal?"
    if "interview" in user_msg:
        reply = "For interviews, prepare STAR stories, practice whiteboard problems, and review common questions for the role."
    elif "learn" in user_msg or "course" in user_msg:
        reply = "To learn systematically, combine a project-based course with practice on small real tasks. For example, a Python + Data Analysis course, then build a portfolio project."
    elif "resume" in user_msg:
        reply = "Highlight achievements with numbers (e.g. 'Improved conversion by 20%') and put tech skills at top under a clear 'Skills' section."
    return jsonify({"reply": reply})

# Simple storage API: view saved analysis
@app.route("/analysis/<int:id>")
@login_required
def view_analysis(id):
    ana = Analysis.query.get_or_404(id)
    if ana.user_id != current_user.id:
        flash("Not authorized", "danger")
        return redirect(url_for("dashboard"))
    import json
    messages = json.loads(ana.messages_json)
    skills = ana.extracted_skills.split(",") if ana.extracted_skills else []
    return render_template("result_chat.html", skills=skills, messages=messages, analysis=ana)


# CLI helper to create DB
@app.cli.command("init-db")
def init_db():
    db.create_all()
    print("DB created at", DB_PATH)

if __name__ == "__main__":
    if not os.path.exists(DB_PATH):
        with app.app_context():
            db.create_all()     

    app.run(debug=True)
