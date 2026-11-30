import os
import json
import csv
import random
import re
import requests
from flask import Flask, request, jsonify, render_template
import os

app = Flask(__name__, static_folder='static', template_folder='templates')

DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "sk-f8ba8b8016e54c65a4f148a4cef859d3")
DEEPSEEK_API_URL = "https://api.deepseek.com/chat/completions"

DATA_DIR = 'word_data'
USER_DIR = 'user_data'
if not os.path.exists(USER_DIR): os.makedirs(USER_DIR)

WORD_POOL = {}

def load_data():
    global WORD_POOL
    WORD_POOL = {}
    
    courses_file = os.path.join(DATA_DIR, 'courses.json')
    if not os.path.exists(courses_file): return
    try:
        with open(courses_file, 'r', encoding='utf-8-sig') as f:
            courses = json.load(f)
            for course in courses:
                WORD_POOL[course['id']] = {"name": course.get('name', '未知'), "unit_num": course.get('unit', 1), "lessons": {}}
    except Exception as e:
        print(f"⚠️ courses.json 格式错误: {e}")
        return

    for filename in os.listdir(DATA_DIR):
        if not filename.endswith('.csv'): continue
        csv_path = os.path.join(DATA_DIR, filename)
        content = None
        try:
            with open(csv_path, 'r', encoding='utf-8-sig') as f: content = f.read()
        except UnicodeDecodeError:
            try:
                with open(csv_path, 'r', encoding='gbk') as f: content = f.read()
            except Exception: continue
        if not content: continue

        reader = csv.DictReader(content.splitlines())
        for row in reader:
            try:
                unit_raw = (row.get('unit') or '1').strip()
                if not unit_raw: continue
                unit_num = int(float(unit_raw))
                word = (row.get('word') or '').strip()
                meaning = (row.get('meaning') or '').strip()
                phrase = (row.get('phrase') or '').strip()
                lesson_raw = (row.get('lesson') or '1').strip()
                if not word or not meaning: continue
                
                unit_id = next((k for k, v in WORD_POOL.items() if v['unit_num'] == unit_num), None)
                if not unit_id: continue
                
                if not lesson_raw: les_name = "Lesson 1"
                elif lesson_raw.isdigit(): les_name = f"Lesson {lesson_raw}"
                elif lesson_raw.lower().startswith("lesson"): 
                    num_str = re.sub(r'\D', '', lesson_raw)
                    les_name = f"Lesson {num_str}" if num_str else "Lesson 1"
                else: les_name = f"Lesson {lesson_raw}"
                    
                if les_name not in WORD_POOL[unit_id]['lessons']: WORD_POOL[unit_id]['lessons'][les_name] = []
                WORD_POOL[unit_id]['lessons'][les_name].append({"word": word, "meaning": meaning, "phrase": phrase})
            except Exception: pass

    for u_data in WORD_POOL.values():
        if u_data['lessons']:
            sorted_items = sorted(u_data['lessons'].items(), key=lambda x: int(re.search(r'\d+', x[0]).group()) if re.search(r'\d+', x[0]) else 0)
            u_data['lessons'] = dict(sorted_items)

load_data()

def extract_knowledge(phrase):
    if not phrase: return ("none", "")
    if "短语" in phrase:
        val = re.split(r'[\u4e00-\u9fa5]', phrase.replace("短语", "").strip())[0].strip()
        if val: return ("phrase", val)
    m = re.search(r'过去式\s*([a-zA-Z]+)', phrase)
    if m: return ("past", m.group(1))
    m = re.search(r'复数\s*([a-zA-Z]+)', phrase)
    if m: return ("plural", m.group(1))
    for kw in ["形近", "同义词", "反义词"]:
        m = re.search(kw + r'\s*([a-zA-Z]+)', phrase)
        if m: return (kw, m.group(1))
    return ("none", "")

def generate_choice_question(w, all_words):
    k_type, k_val = extract_knowledge(w['phrase'])
    prompt, correct_opt, opts = "", "", []
    
    if k_type == "past":
        prompt = f"关于单词 \"{w['word']}\"，它的过去式是什么？"
        correct_opt = k_val
        opts = [correct_opt, w['word'], w['word']+"ing", w['word']+"ed"]
    elif k_type == "plural":
        prompt = f"关于单词 \"{w['word']}\"，它的复数是什么？"
        correct_opt = k_val
        opts = [correct_opt, w['word'], w['word']+"s", w['word']+"es"]
    elif k_type == "phrase" and w['word'] in k_val:
        prompt = f"补全短语：\"{k_val.replace(w['word'], '_____')}\" 横线处填什么？"
        correct_opt = w['word']
        pool = [x['word'] for x in all_words if ' ' not in x['word'] and x['word'] != w['word']]
        opts = [correct_opt] + random.sample(pool, min(3, len(pool)))
    else:
        prompt, correct_opt = f"单词 \"{w['word']}\" 的中文意思是？", w['meaning']
        opts = [correct_opt]
        
    pool = [x['meaning'] for x in all_words if x['meaning'] != correct_opt]
    random.shuffle(pool)
    while len(opts) < 4 and pool:
        o = pool.pop()
        if o not in opts: opts.append(o)
    while len(opts) < 4: opts.append("无")
    
    opts = opts[:4]
    for i in range(1, 4):
        if opts[i] == w['word']: opts[i] += "_err"
        while opts[i] in opts[:i]: opts[i] += "x"
        
    random.shuffle(opts)
    return {"type": "choice", "prompt": prompt, "options": opts, "correct_index": opts.index(correct_opt), "word_data": w}

def generate_variant(w, original_type, step, all_words):
    if step == 1:
        if original_type == 'en2cn':
            return {"type": "spell", "prompt": f"【变式1】\"{w['meaning']}\" 的英文是？（首字母 {w['word'][0]}）", "answer": w['word'], "word_data": w}
        else:
            return {"type": "en2cn", "prompt": f"【变式1】{w['word']} 的中文意思是？", "answer": w['meaning'], "word_data": w}
    else:
        masked = list(w['word'])
        if len(masked) > 0: masked[0] = '_'
        if len(masked) >= 4: masked[1 + random.randint(0, len(masked)-2)] = '_'
        return {"type": "spell", "prompt": f"【变式2】补全单词：\"{''.join(masked)}\" ({w['meaning']}) 完整单词是？", "answer": w['word'], "word_data": w}

def get_lesson_questions(unit_id, lesson_name):
    try:
        words = WORD_POOL[unit_id]['lessons'][lesson_name]
        all_words = [x for u in WORD_POOL.values() for les in u['lessons'].values() for x in les]
        if not all_words: all_words = words
        qs = []
        for i in range(2): qs.append({"type": "en2cn", "prompt": f"{words[i%len(words)]['word']} 的中文意思是？", "answer": words[i%len(words)]['meaning'], "word_data": words[i%len(words)]})
        for i in range(2): qs.append({"type": "spell", "prompt": f"\"{words[(i+2)%len(words)]['meaning']}\" 的英文是？（首字母 {words[(i+2)%len(words)]['word'][0]}）", "answer": words[(i+2)%len(words)]['word'], "word_data": words[(i+2)%len(words)]})
        for i in range(4): qs.append(generate_choice_question(words[(i+4)%len(words)], all_words))
        random.shuffle(qs)
        return qs
    except Exception: return []

def judge_with_llm(word, user_answer, correct_answer):
    def local_judge(ans, correct):
        ans = ans.strip()
        if not ans: return False
        meanings = [m.strip() for m in re.split(r'[；;，,/]', correct) if m.strip()]
        for m in meanings:
            if ans == m: return True
        return False

    if local_judge(user_answer, correct_answer):
        return {"is_correct": True, "msg": ""}

    def fallback():
        return {"is_correct": False, "msg": "（云端暂不可用，已降级本地精确判分）"}

    if not DEEPSEEK_API_KEY or "sk-" not in DEEPSEEK_API_KEY or "xxx" in DEEPSEEK_API_KEY:
        return fallback()

    system_prompt = '判断用户输入是否与标准答案意思一致。必须且只能返回 JSON 格式：{"is_correct": true/false, "msg": "鼓励或指正的短句"}'
    user_prompt = f"单词：{word}\n标准答案：{correct_answer}\n用户输入：{user_answer}"
    headers = {"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"}
    payload = {
        "model": "deepseek-chat",
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        "temperature": 0.1,
        "response_format": {"type": "json_object"}
    }

    try:
        response = requests.post(DEEPSEEK_API_URL, headers=headers, json=payload, timeout=5)
        response.raise_for_status()
        content = response.json()['choices'][0]['message']['content'].strip()
        if content.startswith("```json"): content = content[7:-3].strip()
        elif content.startswith("```"): content = content[3:-3].strip()
        result = json.loads(content)
        if "is_correct" in result and isinstance(result["is_correct"], bool):
            return {"is_correct": result["is_correct"], "msg": result.get("msg", "")}
        raise ValueError()
    except Exception as e:
        print(f"⚠️ 大模型调用异常触发降级: {e}")
        return fallback()

def get_user_file(name): return os.path.join(USER_DIR, f"user_{name}.json")
def get_mistake_file(name): return os.path.join(USER_DIR, f"mistakes_{name}.json")
def load_user(name): return json.load(open(get_user_file(name), 'r', encoding='utf-8')) if os.path.exists(get_user_file(name)) else None
def save_user(user): json.dump(user, open(get_user_file(user['name']), 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
def load_mistakes(name): return json.load(open(get_mistake_file(name), 'r', encoding='utf-8')) if os.path.exists(get_mistake_file(name)) else []
def save_mistakes(name, mistakes): json.dump(mistakes, open(get_mistake_file(name), 'w', encoding='utf-8'), ensure_ascii=False, indent=2)

@app.route('/')
def index(): return render_template('index.html')

@app.route('/api/login', methods=['POST'])
def login():
    name = (request.json.get('name') or '').strip()
    if not name: return jsonify({"status": "error"})
    user = load_user(name)
    if not user:
        user = {"name": name, "theme": "nailong", "flowers": 0, "lessons": {}}
        save_user(user)
        return jsonify({"status": "success", "is_new": True, "user": user})
    return jsonify({"status": "success", "is_new": False, "user": user})

@app.route('/api/set_theme', methods=['POST'])
def set_theme():
    user = load_user(request.json['name'])
    user['theme'] = request.json['theme']
    save_user(user)
    return jsonify({"status": "success"})

@app.route('/api/map', methods=['GET'])
def get_map():
    name = request.args.get('name')
    user = load_user(name)
    if not user: return jsonify({"error": "User not found"})
    
    map_data = []
    prev_unit_passed = True 
    for uid, u_data in sorted(WORD_POOL.items(), key=lambda x: x[1]['unit_num']):
        lessons = []
        unit_passed = True
        for les_name in u_data['lessons'].keys():
            st = user.get('lessons', {}).get(uid, {}).get(les_name, {"done": False, "passed": False})
            if not st['passed']: unit_passed = False
            lessons.append({"name": les_name, "passed": st['passed']})
        if not lessons: unit_passed = False
        map_data.append({"id": uid, "name": u_data['name'], "unit_num": u_data['unit_num'], "lessons": lessons, "unlocked": prev_unit_passed, "passed": unit_passed})
        prev_unit_passed = unit_passed
    return jsonify({"user": user, "map": map_data})

@app.route('/api/questions/<unit_id>/<lesson_name>', methods=['GET'])
def api_get_questions(unit_id, lesson_name): return jsonify({"questions": get_lesson_questions(unit_id, lesson_name)})

@app.route('/check', methods=['POST'])
def check_answer():
    data = request.json
    return jsonify(judge_with_llm(data.get('word', ''), data.get('answer', ''), data.get('correct', '')))

@app.route('/api/submit_lesson', methods=['POST'])
def submit_lesson():
    data = request.json
    name, unit_id, lesson_name = data.get('name'), data.get('unit_id'), data.get('lesson_name')
    user, mistakes = load_user(name), load_mistakes(name)
    if not user: return jsonify({"status": "error"})
    
    for res in data.get('results', []):
        w = res['word_data']
        if res['correct']: user['flowers'] += 1
        else:
            if not any(m['unit_id']==unit_id and m['lesson']==lesson_name and m['word']==w['word'] and m['type']==res['type'] for m in mistakes):
                mistakes.append({"unit_id": unit_id, "lesson": lesson_name, "word": w['word'], "meaning": w['meaning'], "type": res['type'], "corrected": False, "retry": 0})
                
    if 'lessons' not in user: user['lessons'] = {}
    if unit_id not in user['lessons']: user['lessons'][unit_id] = {}
    user['lessons'][unit_id][lesson_name] = {"done": True, "passed": False}
    
    if not any(m['unit_id']==unit_id and m['lesson']==lesson_name and not m['corrected'] for m in mistakes):
        user['lessons'][unit_id][lesson_name]['passed'] = True
        
    save_user(user); save_mistakes(name, mistakes)
    return jsonify({"status": "success", "flowers": user['flowers']})

@app.route('/api/mistakes', methods=['GET'])
def get_mistakes_api(): return jsonify({"mistakes": load_mistakes(request.args.get('name'))})

@app.route('/api/correct_start', methods=['POST'])
def correct_start():
    name, idx = request.json.get('name'), request.json.get('index')
    mistakes = load_mistakes(name)
    if idx >= len(mistakes): return jsonify({"error": "Mistake not found"})
    m = mistakes[idx]
    
    all_words = [x for u in WORD_POOL.values() for les in u['lessons'].values() for x in les]
    w = next((x for x in all_words if x['word'] == m['word']), None)
    if not w: return jsonify({"error": "Word no longer in pool"})
    
    q1 = generate_choice_question(w, all_words) if m['type'] == 'choice' else (
         {"type": "en2cn", "prompt": f"【原题】{w['word']} 的中文意思是？", "answer": w['meaning'], "word_data": w} if m['type'] == 'en2cn' else
         {"type": "spell", "prompt": f"【原题】\"{w['meaning']}\" 的英文是？（首字母 {w['word'][0]}）", "answer": w['word'], "word_data": w})
    if m['type'] == 'choice': q1['prompt'] = "【原题】" + q1['prompt']

    q2 = generate_variant(w, m['type'], 1, all_words)
    q3 = generate_variant(w, m['type'], 2, all_words)
    return jsonify({"questions": [q1, q2, q3], "retry": m['retry']})

@app.route('/api/correct_submit', methods=['POST'])
def correct_submit():
    data = request.json
    name, idx, success = data.get('name'), data.get('index'), data.get('success')
    if data.get('status') == 'quit': return jsonify({"status": "quit"})
    
    mistakes = load_mistakes(name)
    if idx >= len(mistakes): return jsonify({"status": "error"})
    m = mistakes[idx]
    m['retry'] += 1
    user = load_user(name)
    
    if m['retry'] >= 3: user['flowers'] -= 2
    if success:
        m['corrected'] = True
        user['flowers'] += 3
        left = [x for x in mistakes if x['unit_id']==m['unit_id'] and x['lesson']==m['lesson'] and not x['corrected']]
        if not left and m['unit_id'] in user.get('lessons', {}) and m['lesson'] in user['lessons'][m['unit_id']]:
            user['lessons'][m['unit_id']][m['lesson']]['passed'] = True
            
    save_user(user); save_mistakes(name, mistakes)
    return jsonify({"status": "success", "flowers": user['flowers']})

if __name__ == '__main__':
    app.run(debug=True, port=5000)
