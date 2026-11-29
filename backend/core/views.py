from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.shortcuts import get_object_or_404
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from . import services as S
from .models import Course, Question, Skill

User = get_user_model()


# ------------------------------------------------------------------ helpers
def question_payload(q):
  # never includes the correct answer
  data = {"id": q.id, "type": q.type, "prompt": q.prompt,
          "skill": {"id": q.skill_id, "name": q.skill.name}}
  if q.type == Question.QuestionType.MCQ:
    mc = q.multiplechoicequestion
    options = [("A", mc.option_a), ("B", mc.option_b), ("C", mc.option_c), ("D", mc.option_d)]
    data["options"] = [{"label": label, "text": text} for label, text in options if text]
  elif q.type == Question.QuestionType.CODE:
    code = q.codequestion
    data["starter_code"] = code.starter_code
    data["test_cases"] = [{"input": t.input, "expected_output": t.expected_output,
                           "is_hidden": t.is_hidden} for t in code.test_cases.all()]
  return data


def read_answer(request):
  body = request.data
  if "question_id" not in body:
    return None, Response({"detail": "question_id is required."}, status=400)
  seconds = body.get("seconds_taken")
  try:
    seconds = int(seconds) if seconds not in (None, "") else None
  except (TypeError, ValueError):
    return None, Response({"detail": "seconds_taken must be a whole number."}, status=400)
  passed = body.get("passed")
  if isinstance(passed, str):
    passed = passed.lower() == "true"
  return {"question_id": body["question_id"], "answer": body.get("answer", ""),
          "passed": passed, "seconds_taken": seconds}, None


def user_payload(user):
  return {"id": user.id, "username": user.username}


# ------------------------------------------------------------------ auth
@api_view(["POST"])
@permission_classes([AllowAny])
def register(request):
  username = str(request.data.get("username", "")).strip()
  password = str(request.data.get("password", ""))
  if not username or not password:
    return Response({"detail": "username and password are required."}, status=400)
  if User.objects.filter(username__iexact=username).exists():
    return Response({"detail": "That username is taken."}, status=400)
  try:
    validate_password(password, user=User(username=username))
  except ValidationError as e:
    return Response({"detail": " ".join(e.messages)}, status=400)
  try:
    user = User.objects.create_user(username=username, password=password)
  except IntegrityError:
    return Response({"detail": "That username is taken."}, status=400)
  token, _ = Token.objects.get_or_create(user=user)
  return Response({"token": token.key, "user": user_payload(user)}, status=201)


@api_view(["POST"])
@permission_classes([AllowAny])
def login(request):
  user = authenticate(username=request.data.get("username", ""),
                      password=request.data.get("password", ""))
  if user is None:
    return Response({"detail": "Wrong username or password."}, status=400)
  token, _ = Token.objects.get_or_create(user=user)
  return Response({"token": token.key, "user": user_payload(user)})


@api_view(["POST"])
def logout(request):
  Token.objects.filter(user=request.user).delete()
  return Response(status=204)


@api_view(["GET"])
def me(request):
  return Response(user_payload(request.user))


# ------------------------------------------------------------------ courses and progress
@api_view(["GET"])
def courses(request):
  return Response([{"id": c.id, "name": c.name,
                    "skills": [{"id": s.id, "name": s.name} for s in c.skill_set.order_by("id")]}
                   for c in Course.objects.order_by("id")])


@api_view(["GET"])
def progress(request, course_id):
  course = get_object_or_404(Course, pk=course_id)
  return Response(S.course_progress(request.user, course))


# ------------------------------------------------------------------ practice
@api_view(["GET"])
def next_question(request, skill_id):
  skill = get_object_or_404(Skill, pk=skill_id)
  q = S.next_practice_question(request.user, skill)
  if q is None:
    return Response({"detail": "This skill has no questions yet."}, status=404)
  return Response(question_payload(q))


@api_view(["POST"])
def submit_answer(request):
  data, error = read_answer(request)
  if error:
    return error
  if not Question.objects.filter(pk=data["question_id"]).exists():
    return Response({"detail": "Question not found."}, status=404)
  try:
    return Response(S.record_practice_answer(request.user, **data))
  except S.GradingError as e:
    return Response({"detail": str(e)}, status=400)


# ------------------------------------------------------------------ placement
@api_view(["GET", "POST"])
def placement(request, course_id):
  course = get_object_or_404(Course, pk=course_id)
  result = {}
  if request.method == "POST":
    data, error = read_answer(request)
    if error:
      return error
    if not Question.objects.filter(pk=data["question_id"], skill__course=course).exists():
      return Response({"detail": "Question not found in this course."}, status=404)
    try:
      correct, answer = S.record_placement_answer(request.user, course, **data)
    except S.GradingError as e:
      return Response({"detail": str(e)}, status=400)
    result = {"correct": correct, "correct_answer": answer}
  session, q = S.next_placement_question(request.user, course)
  result["placement"] = S.placement_status(session)
  result["question"] = question_payload(q) if q else None
  return Response(result)
