"""Приймання етапу 1 (частина 2, 11.2): сорок віртуальних учнів проходять перевірку з п'яти завдань;
рівні й бали збігаються з обчисленими окремо; жодна відповідь не губиться під час розривів
і перезапуску; коди відповідей приймаються; файл для заміру має стовпці «Раунду»."""

import random
import time

from fastapi.testclient import TestClient

from raund import answer_code as AC
from raund import lessons as L
from raund import scoring
from raund import tasks as T
from raund.sim import correct_answer, wrong_answer

from conftest import LOCAL, PASSWORD, insts_of, make_app, new_lesson, student

N = 40


def test_forty_students(tmp_path, monkeypatch):
    rng = random.Random(2026)
    app = make_app(tmp_path)
    codes = [f"А{k:02d}" for k in range(1, N + 1)]
    final, sent_ok = {}, {}          # код → {завдання: остання відповідь}; що сервер підтвердив
    with TestClient(app, client=LOCAL) as Tc:
        Tc.post("/api/t/setup", json={"login": "owner", "password": PASSWORD})
        cid, lid, join = new_lesson(Tc, "py-demo", codes=N)
        clients = {c: student(app, join, c) for c in codes}
        assert Tc.post(f"/api/t/lessons/{lid}/check/open", json={}).status_code == 200
        insts = {}
        for c in codes:
            v = clients[c].get(f"/api/s/{join}/state").json()
            assert len(v["check"]["tasks"]) == 5
            insts[c] = insts_of(app, lid, c)

        def send(cl, c, ans_plan):
            for tid, versions in ans_plan.items():
                for seq, a in versions:                      # повтори й запізнілі старі версії
                    r = cl.put(f"/api/s/{join}/answer", json={"task": tid, "answer": a, "seq": seq})
                    assert r.status_code == 200
                    if r.json()["seq"] == seq:
                        sent_ok.setdefault(c, {})[tid] = (seq, a)

        def plan_for(c):
            plan, last = {}, {}
            err = rng.choice([0.0, 0.2, 0.5, 0.8])
            for inst in insts[c]:
                good = rng.random() >= err
                a = correct_answer(inst) if good else wrong_answer(inst, rng)
                seqs = [(10, wrong_answer(inst, rng)), (20, a)]
                if rng.random() < 0.4:
                    seqs.append((20, a))                    # повтор після розриву
                if rng.random() < 0.4:
                    seqs.append((10, correct_answer(inst)))  # запізніла стара версія
                if rng.random() < 0.3:
                    rng.shuffle(seqs)                        # порядок доставки після відновлення зв'язку
                plan[inst["id"]] = seqs
                last[inst["id"]] = a                         # найновіша версія (seq 20)
            return plan, last

        for c in codes[:20]:                                 # перша половина — до перезапуску
            plan, last = plan_for(c)
            send(clients[c], c, plan)
            final[c] = last
        cookies = {c: dict(cl.cookies) for c, cl in clients.items()}
        tcookies = dict(Tc.cookies)
    app.state.db.close()

    app2 = make_app(tmp_path)                                # перезапуск посеред перевірки
    offline = set(rng.sample(codes[20:], 8))                 # п'ята частина класу — без зв'язку
    with TestClient(app2, cookies=tcookies) as Tc:
        clients = {c: TestClient(app2, cookies=cookies[c]) for c in codes}
        chat = []
        for c in codes[20:]:
            plan, last = plan_for(c)
            final[c] = last
            if c in offline:
                v = clients[c].get(f"/api/s/{join}/state").json()
                chat.append(f"{c}: {AC.encode(v['me']['lesson_id'], v['me']['code_lat'], insts[c], last, v['check']['mac_key'])}")
            else:
                send(clients[c], c, plan)
        for c in codes:
            if c not in offline:
                assert clients[c].post(f"/api/s/{join}/submit", json={"idem": "s-" + c}).status_code == 200
        res = Tc.post(f"/api/t/lessons/{lid}/codes", json={"codes": AC.extract("\n".join(chat))}).json()["results"]
        assert len(res) == 8 and all(r["ok"] for r in res)
        st = Tc.get(f"/api/t/lessons/{lid}").json()
        for s in st["students"]:
            if s["attempt"]["offline_state"] == "pending":
                Tc.post(f"/api/t/attempts/{s['attempt']['id']}/offline", json={"accept": True})

        real = time.time
        monkeypatch.setattr(L, "now", lambda: real() + 8 * 60 + 120)
        app2.state.db.sync(L.tick)
        monkeypatch.setattr(L, "now", real)

        approve = {c for i, c in enumerate(codes) if i % 2 == 0}   # учитель зараховує пояснення парним
        for item in Tc.get(f"/api/t/lessons/{lid}/queue").json():
            ok = item["code"] in approve
            ds = [{"task": t["id"], "part": p["i"], "ok": ok} for t in item["tasks"] for p in t["parts"]]
            assert Tc.post(f"/api/t/attempts/{item['attempt_id']}/explain", json={"decisions": ds}).status_code == 200
        assert Tc.post(f"/api/t/lessons/{lid}/publish", json={"pending": "fail"}).status_code == 200
        st = Tc.get(f"/api/t/lessons/{lid}").json()
        got = {s["code"]: s["attempt"] for s in st["students"]}

        # жодна підтверджена відповідь не загубилась
        stored = app2.state.db.sync(lambda c: {(r[0], r[1]): (r[2], r[3]) for r in c.execute(
            "SELECT s.code, a2.task_id, a2.seq, a2.answer_json FROM answer a2 JOIN attempt a ON a.id=a2.attempt_id"
            " JOIN student s ON s.id=a.student_id WHERE a.lesson_id=?", (lid,)).fetchall()})
        for c, m in sent_ok.items():
            for tid, (seq, _) in m.items():
                assert stored[(c, tid)][0] >= seq

        # рівні й бали — обчислені окремо від сервера
        for c in codes:
            by = {1: [], 2: [], 3: []}
            for inst in insts[c]:
                a = T.clean_answer(inst, final[c][inst["id"]])
                if c in offline:
                    a = L.with_oral([inst], {inst["id"]: a} if a is not None else {}, {}).get(inst["id"], a)
                    a = T.clean_answer(inst, a)
                res = T.grade(inst, a)
                res = [(1 if c in approve else 0) if r is None else r for r in res]
                if not inst["prev"]:
                    by[inst["level"]] += res
            level, _ = scoring.level_from_parts(by)
            assert got[c]["level"] == level, (c, got[c], by)
            assert got[c]["points"] == scoring.pts(1, level)
            assert got[c]["source"] == ("code" if c in offline else "online")

        csv = Tc.get(f"/api/t/lessons/{lid}/export.csv").text.lstrip("﻿").splitlines()
        assert csv[0].split(";")[:10] == ["клас", "тема", "умова", "дата", "код", "команда", "базовий", "досягнутий",
                                          "бали", "бал_команди"]
        assert len(csv) == N + 1
        levels = [got[c]["level"] for c in codes]
        assert len(set(levels)) >= 3                         # клас справді різний
    app2.state.db.close()
