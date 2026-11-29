from django.db import transaction

from . import adaptive as A
from .models import Attempt, PlacementSession, Question, Skill, UserSkill


class GradingError(ValueError):
  pass


# ------------------------------------------------------------------ grading
def normalize(text):
  return " ".join(str(text).split()).casefold()


def correct_answer(question):
  if question.type == Question.QuestionType.MCQ:
    return question.multiplechoicequestion.answer
  if question.type == Question.QuestionType.FILL:
    return question.fillquestion.answer
  return question.codequestion.reference_solution


def grade(question, answer, passed=None):
  if question.type == Question.QuestionType.MCQ:
    return str(answer).strip().upper() == question.multiplechoicequestion.answer
  if question.type == Question.QuestionType.FILL:
    return normalize(answer) == normalize(question.fillquestion.answer)
  if question.type == Question.QuestionType.CODE:
    if passed is None:
      raise GradingError("Code questions need `passed` (true/false) from the browser's test run.")
    return bool(passed)
  raise GradingError(f"Unknown question type: {question.type}")


# ------------------------------------------------------------------ helpers
def difficulty_of(question):
  return question.difficulty if question.difficulty is not None else A.DEFAULT_DIFFICULTY


def candidates(questions):
  return [{"id": q.id, "difficulty": difficulty_of(q), "type": q.type} for q in questions]


def get_user_skill(user, skill, lock=False):
  user_skill, _ = UserSkill.objects.get_or_create(user=user, skill=skill)
  if lock:
    user_skill = UserSkill.objects.select_for_update().get(pk=user_skill.pk)
  if not A.is_valid_belief(user_skill.belief):
    user_skill.belief = A.even_belief()
    user_skill.level = A.estimate(user_skill.belief)
    user_skill.save()
  return user_skill


def apply_elo(question, expected, correct):
  question.difficulty = A.update_difficulty(difficulty_of(question), question.n_attempts,
                                             expected, correct)
  question.n_attempts += 1
  question.save(update_fields=["difficulty", "n_attempts"])


def recent_ids(user, **filters):
  return list(Attempt.objects.filter(user=user, **filters).order_by("-created_at")
              .values_list("question_id", flat=True)[:A.RECENT_TO_SKIP])


def skill_progress(user_skill):
  belief = user_skill.belief if A.is_valid_belief(user_skill.belief) else A.even_belief()
  return {
    "skill_id": user_skill.skill_id,
    "skill": user_skill.skill.name,
    "level": round(A.estimate(belief), 2),
    "mastery": round(A.mastery(belief), 2),
    "answer_counts": user_skill.answer_counts,
    "belief": [round(p, 3) for p in belief],
  }


# ------------------------------------------------------------------ practice
def next_practice_question(user, skill):
  user_skill = get_user_skill(user, skill)
  chosen = A.choose_question(user_skill.belief, candidates(Question.objects.filter(skill=skill)),
                             recent_ids=recent_ids(user, question__skill=skill),
                             target=A.PRACTICE_TARGET)
  return Question.objects.get(pk=chosen["id"]) if chosen else None


def record_practice_answer(user, question_id, answer, passed=None, seconds_taken=None):
  with transaction.atomic():
    question = Question.objects.select_for_update().get(pk=question_id)
    correct = grade(question, answer, passed)
    user_skill = get_user_skill(user, question.skill, lock=True)

    difficulty = difficulty_of(question)
    expected = A.expected_p_correct(user_skill.belief, difficulty, question.type)
    user_skill.belief = A.update_belief(user_skill.belief, difficulty, question.type, correct,
                                        drift=A.PRACTICE_DRIFT)
    user_skill.level = A.estimate(user_skill.belief)
    user_skill.answer_counts += 1
    user_skill.save()
    apply_elo(question, expected, correct)
    Attempt.objects.create(user=user, question=question, answer=str(answer), correct=correct,
                           expected=expected, seconds_taken=seconds_taken,
                           mode=Attempt.Mode.PRACTICE)
  return {"correct": correct, "correct_answer": correct_answer(question),
          "skill": skill_progress(user_skill)}


def course_progress(user, course):
  placement = PlacementSession.objects.filter(user=user, course=course).first()
  return {
    "course_id": course.id,
    "course": course.name,
    "placement": None if placement is None else {
      "finished": placement.finished, "answer_counts": placement.answer_counts},
    "skills": [skill_progress(get_user_skill(user, s))
               for s in Skill.objects.filter(course=course).order_by("id")],
  }


# ------------------------------------------------------------------ placement
def get_placement(user, course, lock=False):
  session, _ = PlacementSession.objects.get_or_create(
    user=user, course=course, defaults={"belief": A.even_belief()})
  if lock:
    session = PlacementSession.objects.select_for_update().get(pk=session.pk)
  return session


def next_placement_question(user, course):
  session = get_placement(user, course)
  if session.finished:
    return session, None
  asked = Attempt.objects.filter(user=user, mode=Attempt.Mode.PLACEMENT,
                                 question__skill__course=course).values_list("question_id", flat=True)
  pool = Question.objects.filter(skill__course=course).exclude(id__in=list(asked))
  chosen = A.choose_question(session.belief, candidates(pool), target=A.PLACEMENT_TARGET)
  if chosen is None:
    finish_placement(session)
    return session, None
  return session, Question.objects.get(pk=chosen["id"])


def record_placement_answer(user, course, question_id, answer, passed=None, seconds_taken=None):
  with transaction.atomic():
    session = get_placement(user, course, lock=True)
    if session.finished:
      raise GradingError("This placement quiz is already finished.")
    question = Question.objects.select_for_update().get(pk=question_id, skill__course=course)
    correct = grade(question, answer, passed)

    difficulty = difficulty_of(question)
    expected = A.expected_p_correct(session.belief, difficulty, question.type)
    session.belief = A.update_belief(session.belief, difficulty, question.type, correct, drift=0)
    session.answer_counts += 1
    session.save()
    apply_elo(question, expected, correct)
    Attempt.objects.create(user=user, question=question, answer=str(answer), correct=correct,
                           expected=expected, seconds_taken=seconds_taken,
                           mode=Attempt.Mode.PLACEMENT)
    if A.placement_done(session.belief, session.answer_counts):
      finish_placement(session)
  return correct, correct_answer(question)


def finish_placement(session):
  # seed every skill not practiced yet
  session.finished = True
  session.save()
  for skill in Skill.objects.filter(course=session.course):
    user_skill = get_user_skill(session.user, skill)
    if user_skill.answer_counts == 0:
      user_skill.belief = list(session.belief)
      user_skill.level = A.estimate(session.belief)
      user_skill.save()


def placement_status(session):
  return {
    "course_id": session.course_id,
    "finished": session.finished,
    "answer_counts": session.answer_counts,
    "level": round(A.estimate(session.belief), 2),
    "confidence": round(max(session.belief), 2),
  }
