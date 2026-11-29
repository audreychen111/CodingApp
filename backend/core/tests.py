"""Run with:  py manage.py test core"""
import csv
import random
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APITestCase

from core import adaptive as A
from core.models import (
  Attempt, CodeQuestion, Course, FillQuestion, MultipleChoiceQuestion, PlacementSession,
  Question, Skill, UserSkill,
)


class BeliefTests(SimpleTestCase):
  def test_belief_always_adds_up_to_one(self):
    b = A.even_belief()
    for correct in [True, False, True, True]:
      b = A.update_belief(b, 3, "mcq", correct)
      self.assertAlmostEqual(sum(b), 1.0)

  def test_level_means_fifty_fifty(self):
    self.assertAlmostEqual(A.p_correct(3, 3, "fill"), 0.5)
    self.assertAlmostEqual(A.p_correct(3, 3, "mcq"), 0.625)

  def test_worked_example_from_design(self):
    b = A.update_belief(A.even_belief(), 3, "fill", True, drift=0)
    self.assertEqual([round(p, 3) for p in b], [0.013, 0.062, 0.2, 0.338, 0.387])

  def test_right_raises_and_wrong_lowers(self):
    start = A.even_belief()
    self.assertGreater(A.estimate(A.update_belief(start, 3, "fill", True)), A.estimate(start))
    self.assertLess(A.estimate(A.update_belief(start, 3, "fill", False)), A.estimate(start))

  def test_correct_mcq_counts_less_but_wrong_counts_the_same(self):
    start = A.even_belief()
    up_fill = A.estimate(A.update_belief(start, 3, "fill", True, drift=0))
    up_mcq = A.estimate(A.update_belief(start, 3, "mcq", True, drift=0))
    self.assertLess(up_mcq, up_fill)
    down_fill = A.update_belief(start, 3, "fill", False, drift=0)
    down_mcq = A.update_belief(start, 3, "mcq", False, drift=0)
    for a, b in zip(down_fill, down_mcq):
      self.assertAlmostEqual(a, b)

  def test_drift_caps_confidence(self):
    b = A.even_belief()
    for _ in range(200):
      b = A.update_belief(b, 3, "fill", True, drift=0.02)
    self.assertLessEqual(max(b), 1 - 0.8 * 0.02 + 1e-9)


class PlacementRuleTests(SimpleTestCase):
  def test_needs_minimum_questions(self):
    confident = [0.0, 0.0, 0.9, 0.1, 0.0]
    self.assertFalse(A.placement_done(confident, A.PLACEMENT_MIN - 1))
    self.assertTrue(A.placement_done(confident, A.PLACEMENT_MIN))

  def test_stops_at_maximum(self):
    self.assertTrue(A.placement_done(A.even_belief(), A.PLACEMENT_MAX))


class EloTests(SimpleTestCase):
  def test_surprise_moves_difficulty_the_right_way(self):
    self.assertLess(A.update_difficulty(3.0, 0, expected=0.3, correct=True), 3.0)
    self.assertGreater(A.update_difficulty(3.0, 0, expected=0.9, correct=False), 3.0)

  def test_step_shrinks_with_more_answers(self):
    early = 3.0 - A.update_difficulty(3.0, 0, 0.5, True)
    late = 3.0 - A.update_difficulty(3.0, 200, 0.5, True)
    self.assertLess(late, early)


class ChooseQuestionTests(SimpleTestCase):
  def test_picks_closest_to_target(self):
    belief = [0.0, 1.0, 0.0, 0.0, 0.0]
    qs = [{"id": i, "difficulty": d, "type": "fill"} for i, d in enumerate([0.5, 1.5, 2.5, 4.5])]
    chosen = A.choose_question(belief, qs, target=0.7, top_k=1)
    self.assertEqual(chosen["id"], 1)

  def test_skips_recent_unless_nothing_left(self):
    qs = [{"id": 1, "difficulty": 2, "type": "fill"}, {"id": 2, "difficulty": 2, "type": "fill"}]
    self.assertEqual(A.choose_question(A.even_belief(), qs, recent_ids=[1], top_k=1)["id"], 2)
    self.assertIsNotNone(A.choose_question(A.even_belief(), qs, recent_ids=[1, 2]))

  def test_empty_returns_none(self):
    self.assertIsNone(A.choose_question(A.even_belief(), []))


class SimulationTests(SimpleTestCase):
  def test_estimates_get_close_to_true_level(self):
    rng = random.Random(0)
    errors = []
    questions = [{"id": i, "difficulty": d, "type": "fill"}
                 for i, d in enumerate([1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5] * 5)]
    for _ in range(100):
      true_level = rng.uniform(1, 5)
      b = A.even_belief()
      for _ in range(20):
        q = A.choose_question(b, questions, target=0.5, rng=rng)
        correct = rng.random() < A.p_correct(true_level, q["difficulty"], q["type"])
        b = A.update_belief(b, q["difficulty"], q["type"], correct, drift=0)
      errors.append(abs(A.estimate(b) - true_level))
    self.assertLess(sum(errors) / len(errors), 0.6)


def make_bank(course_name="advanced", per_skill=12):
  course = Course.objects.create(name=course_name)
  skills = [Skill.objects.create(course=course, name=n) for n in ["pandas basics", "css styling"]]
  for skill in skills:
    for i in range(per_skill):
      q = Question.objects.create(skill=skill, type="mcq", prompt=f"{skill.name} q{i}",
                                  difficulty=1 + i % 4)
      MultipleChoiceQuestion.objects.create(question=q, option_a="right", option_b="wrong",
                                            option_c="nope", option_d="", answer="A")
  fill = Question.objects.create(skill=skills[0], type="fill", prompt="plt.____(x, y)", difficulty=2)
  FillQuestion.objects.create(question=fill, answer="bar")
  code = Question.objects.create(skill=skills[0], type="code", prompt="store ages", difficulty=4)
  CodeQuestion.objects.create(question=code, reference_solution="ages = df['Age'].dropna()")
  return course, skills, fill, code


class AuthTests(APITestCase):
  def test_register_login_me_logout(self):
    r = self.client.post("/api/auth/register/", {"username": "liz", "password": "pandas-rocks-42"})
    self.assertEqual(r.status_code, 201)
    r = self.client.post("/api/auth/login/", {"username": "liz", "password": "pandas-rocks-42"})
    self.assertEqual(r.status_code, 200)
    self.client.credentials(HTTP_AUTHORIZATION="Token " + r.data["token"])
    self.assertEqual(self.client.get("/api/auth/me/").data["username"], "liz")
    self.assertEqual(self.client.post("/api/auth/logout/").status_code, 204)
    self.assertEqual(self.client.get("/api/auth/me/").status_code, 401)

  def test_duplicate_username_and_weak_password(self):
    self.client.post("/api/auth/register/", {"username": "liz", "password": "pandas-rocks-42"})
    r = self.client.post("/api/auth/register/", {"username": "LIZ", "password": "pandas-rocks-42"})
    self.assertEqual(r.status_code, 400)
    r = self.client.post("/api/auth/register/", {"username": "amy", "password": "123"})
    self.assertEqual(r.status_code, 400)

  def test_wrong_password(self):
    self.client.post("/api/auth/register/", {"username": "liz", "password": "pandas-rocks-42"})
    r = self.client.post("/api/auth/login/", {"username": "liz", "password": "nope"})
    self.assertEqual(r.status_code, 400)

  def test_endpoints_need_login(self):
    self.assertEqual(self.client.get("/api/courses/").status_code, 401)


class LoggedInTestCase(APITestCase):
  def setUp(self):
    self.course, self.skills, self.fill, self.code = make_bank()
    r = self.client.post("/api/auth/register/", {"username": "liz", "password": "pandas-rocks-42"})
    self.user_id = r.data["user"]["id"]
    self.client.credentials(HTTP_AUTHORIZATION="Token " + r.data["token"])


class PracticeTests(LoggedInTestCase):
  def test_courses_list(self):
    data = self.client.get("/api/courses/").data
    self.assertEqual(data[0]["name"], "advanced")
    self.assertEqual(len(data[0]["skills"]), 2)

  def test_next_question_hides_answer(self):
    r = self.client.get(f"/api/skills/{self.skills[1].id}/next/")
    self.assertEqual(r.status_code, 200)
    self.assertNotIn("answer", str(r.data["options"]).lower())
    self.assertEqual([o["label"] for o in r.data["options"]], ["A", "B", "C"])

  def test_answer_updates_belief_elo_and_log(self):
    q = self.client.get(f"/api/skills/{self.skills[1].id}/next/").data
    before = Question.objects.get(pk=q["id"]).difficulty
    r = self.client.post("/api/answers/", {"question_id": q["id"], "answer": "a"})
    self.assertEqual(r.status_code, 200)
    self.assertTrue(r.data["correct"])
    self.assertEqual(r.data["correct_answer"], "A")
    self.assertGreater(r.data["skill"]["level"], 3.0)
    us = UserSkill.objects.get(user_id=self.user_id, skill=self.skills[1])
    self.assertEqual(us.answer_counts, 1)
    self.assertAlmostEqual(sum(us.belief), 1.0)
    q_after = Question.objects.get(pk=q["id"])
    self.assertLess(q_after.difficulty, before)
    self.assertEqual(q_after.n_attempts, 1)
    attempt = Attempt.objects.get()
    self.assertEqual(attempt.mode, "practice")
    self.assertIsNotNone(attempt.expected)

  def test_wrong_answer_lowers_level(self):
    q = self.client.get(f"/api/skills/{self.skills[1].id}/next/").data
    r = self.client.post("/api/answers/", {"question_id": q["id"], "answer": "B"})
    self.assertFalse(r.data["correct"])
    self.assertLess(r.data["skill"]["level"], 3.0)

  def test_fill_ignores_case_and_spaces(self):
    r = self.client.post("/api/answers/", {"question_id": self.fill.id, "answer": "  BAR "})
    self.assertTrue(r.data["correct"])

  def test_code_needs_passed(self):
    r = self.client.post("/api/answers/", {"question_id": self.code.id, "answer": "x"})
    self.assertEqual(r.status_code, 400)
    r = self.client.post("/api/answers/", {"question_id": self.code.id,
                                           "answer": "ages = df['Age'].dropna()", "passed": True})
    self.assertTrue(r.data["correct"])

  def test_bad_requests(self):
    self.assertEqual(self.client.post("/api/answers/", {"answer": "A"}).status_code, 400)
    self.assertEqual(self.client.post("/api/answers/", {"question_id": 9999}).status_code, 404)
    self.assertEqual(self.client.get("/api/skills/9999/next/").status_code, 404)

  def test_progress(self):
    data = self.client.get(f"/api/courses/{self.course.id}/progress/").data
    self.assertEqual(len(data["skills"]), 2)
    self.assertEqual(data["skills"][0]["level"], 3.0)
    self.assertIsNone(data["placement"])


class PlacementTests(LoggedInTestCase):
  def answer_until_done(self, choose):
    r = self.client.get(f"/api/courses/{self.course.id}/placement/").data
    steps = 0
    while r["question"] is not None:
      q = r["question"]
      answer = "A" if q["type"] == "mcq" else "bar"
      payload = {"question_id": q["id"], "answer": answer if choose(q) else "B"}
      if q["type"] == "code":
        payload["passed"] = choose(q)
      r = self.client.post(f"/api/courses/{self.course.id}/placement/", payload).data
      steps += 1
    return r, steps

  def test_strong_student_places_high_and_seeds_skills(self):
    r, steps = self.answer_until_done(lambda q: True)
    self.assertTrue(r["placement"]["finished"])
    self.assertGreaterEqual(steps, A.PLACEMENT_MIN)
    self.assertLessEqual(steps, A.PLACEMENT_MAX)
    self.assertGreater(r["placement"]["level"], 4)
    us = UserSkill.objects.get(user_id=self.user_id, skill=self.skills[1])
    self.assertGreater(us.level, 4)
    self.assertTrue(PlacementSession.objects.get().finished)
    self.assertTrue(Attempt.objects.filter(mode="placement").exists())

  def test_weak_student_places_low(self):
    r, _ = self.answer_until_done(lambda q: False)
    self.assertLess(r["placement"]["level"], 2)

  def test_never_repeats_a_question(self):
    self.answer_until_done(lambda q: True)
    ids = list(Attempt.objects.filter(mode="placement").values_list("question_id", flat=True))
    self.assertEqual(len(ids), len(set(ids)))

  def test_question_from_other_course_rejected(self):
    other_course, other_skills, _, _ = make_bank("beginner", per_skill=1)
    other_q = Question.objects.filter(skill__course=other_course).first()
    r = self.client.post(f"/api/courses/{self.course.id}/placement/",
                         {"question_id": other_q.id, "answer": "A"})
    self.assertEqual(r.status_code, 404)

  def test_practiced_skill_keeps_its_own_belief(self):
    q = self.client.get(f"/api/skills/{self.skills[0].id}/next/").data
    self.client.post("/api/answers/", {"question_id": q["id"], "answer": "B", "passed": False})
    before = UserSkill.objects.get(user_id=self.user_id, skill=self.skills[0]).belief
    self.answer_until_done(lambda q: True)
    after = UserSkill.objects.get(user_id=self.user_id, skill=self.skills[0]).belief
    self.assertEqual(before, after)


HEADER = ["prompt", "type", "skill", "difficulty", "option a", "option b", "option c",
          "option d", "answer"]
GOOD = [
  ["What is 1.0?", "mcq", "data types", "1", "int", "float", "str", "bool", "B"],
  ["plt.____(x, y)", "fill", "visualization", "2", "", "", "", "", "bar"],
  ["Swap a and b", "code", "variables", "4", "", "", "", "", "a, b = b, a"],
  ["Explain lists", "frq", "lists", "3", "", "", "", "", "anything"],
]


class ImportTests(TestCase):
  def write_csv(self, rows):
    folder = tempfile.mkdtemp()
    path = Path(folder) / "bank.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
      csv.writer(f).writerows([HEADER, *rows])
    return str(path)

  def run_import(self, path, *extra):
    out = StringIO()
    call_command("import_questions", path, "--course", "advanced", *extra, stdout=out, stderr=StringIO())
    return out.getvalue()

  def test_imports_each_type_and_skips_frq(self):
    out = self.run_import(self.write_csv(GOOD))
    self.assertIn("3 new", out)
    self.assertIn("1 skipped", out)
    self.assertEqual(MultipleChoiceQuestion.objects.get().answer, "B")
    self.assertEqual(FillQuestion.objects.get().answer, "bar")
    self.assertEqual(Question.objects.get(type="code").codequestion.reference_solution, "a, b = b, a")

  def test_reimport_updates_but_keeps_elo(self):
    path = self.write_csv(GOOD)
    self.run_import(path)
    q = Question.objects.get(type="mcq")
    q.difficulty, q.n_attempts = 1.37, 5
    q.save()
    out = self.run_import(path)
    self.assertIn("3 updated", out)
    self.assertEqual(Question.objects.count(), 3)
    self.assertEqual(Question.objects.get(type="mcq").difficulty, 1.37)

  def test_bad_rows_import_nothing(self):
    bad = GOOD + [["Broken", "mcq", "x", "2", "a", "b", "", "", "C"]]
    with self.assertRaises(CommandError):
      self.run_import(self.write_csv(bad))
    self.assertEqual(Question.objects.count(), 0)

  def test_dry_run_saves_nothing(self):
    out = self.run_import(self.write_csv(GOOD), "--dry-run")
    self.assertIn("Dry run OK", out)
    self.assertEqual(Question.objects.count(), 0)
