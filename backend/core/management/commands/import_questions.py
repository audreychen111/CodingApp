"""Import questions from the question bank (.xlsx or .csv).

  py manage.py import_questions bank.xlsx --sheet Advanced --course advanced [--dry-run]

Re-running updates questions (matched by skill + prompt) and keeps Elo ratings once answered.
"""
import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import (
  CodeQuestion, Course, FillQuestion, MultipleChoiceQuestion, Question, Skill,
)

COLUMNS = ["prompt", "type", "skill", "difficulty", "option a", "option b", "option c",
           "option d", "answer"]
TYPES = {"mcq", "fill", "code"}
OPTION_MAX = 255


def clean(value):
  if value is None:
    return ""
  if isinstance(value, float) and value.is_integer():
    value = int(value)
  return str(value).strip()


def read_rows(path, sheet):
  if path.suffix.lower() == ".csv":
    with open(path, newline="", encoding="utf-8-sig") as f:
      rows = list(csv.reader(f))
  elif path.suffix.lower() in (".xlsx", ".xlsm"):
    try:
      import openpyxl
    except ImportError:
      raise CommandError("Reading .xlsx needs openpyxl: pip install -r requirements.txt")
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if sheet and sheet not in workbook.sheetnames:
      raise CommandError(f"No sheet named {sheet!r}. Sheets: {', '.join(workbook.sheetnames)}")
    ws = workbook[sheet] if sheet else workbook.worksheets[0]
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
  else:
    raise CommandError("Use a .xlsx or .csv file.")
  if not rows:
    raise CommandError("The file is empty.")
  header = [clean(h).lower().replace("_", " ") for h in rows[0]]
  missing = [c for c in COLUMNS if c not in header]
  if missing:
    raise CommandError(f"Missing columns: {', '.join(missing)}")
  index = {c: header.index(c) for c in COLUMNS}
  for number, row in enumerate(rows[1:], start=2):
    values = {c: clean(row[i]) if i < len(row) else "" for c, i in index.items()}
    if any(values.values()):
      yield number, values


def check_row(values):
  """Return a list of problems with one row (empty list = fine)."""
  problems = []
  for field in ("prompt", "type", "skill", "answer"):
    if not values[field]:
      problems.append(f"{field} is empty")
  try:
    difficulty = float(values["difficulty"])
    if not 1 <= difficulty <= 5:
      problems.append("difficulty must be between 1 and 5")
  except ValueError:
    problems.append(f"difficulty {values['difficulty']!r} is not a number")
  if values["type"].lower() == "mcq":
    letter = values["answer"].upper()
    if letter not in "ABCD" or len(letter) != 1:
      problems.append(f"mcq answer must be A, B, C or D, not {values['answer']!r}")
    elif not values[f"option {letter.lower()}"]:
      problems.append(f"answer is {letter} but option {letter.lower()} is empty")
    if not values["option a"] or not values["option b"]:
      problems.append("mcq needs at least options a and b")
    for opt in "abcd":
      if len(values[f"option {opt}"]) > OPTION_MAX:
        problems.append(f"option {opt} is longer than {OPTION_MAX} characters")
  return problems


class Command(BaseCommand):
  help = "Import questions from the question bank spreadsheet (.xlsx or .csv)."

  def add_arguments(self, parser):
    parser.add_argument("file")
    parser.add_argument("--course", required=True, help="e.g. beginner, intermediate, advanced")
    parser.add_argument("--sheet", help="tab name in an .xlsx file (default: first tab)")
    parser.add_argument("--dry-run", action="store_true", help="check the file, save nothing")

  def handle(self, *args, **opts):
    path = Path(opts["file"])
    if not path.exists():
      raise CommandError(f"File not found: {path}")

    rows, errors, skipped = [], [], 0
    for number, values in read_rows(path, opts["sheet"]):
      qtype = values["type"].lower()
      if qtype == "frq":
        skipped += 1
        self.stdout.write(self.style.WARNING(f"Row {number}: skipped (frq is not supported)"))
        continue
      if qtype not in TYPES:
        errors.append(f"Row {number}: type must be mcq, fill or code, not {values['type']!r}")
        continue
      problems = check_row(values)
      if problems:
        errors.append(f"Row {number}: " + "; ".join(problems))
      else:
        rows.append(values)

    if errors:
      for e in errors:
        self.stderr.write(self.style.ERROR(e))
      raise CommandError(f"{len(errors)} row(s) have problems. Nothing was imported.")
    if opts["dry_run"]:
      self.stdout.write(self.style.SUCCESS(f"Dry run OK: {len(rows)} questions ready, {skipped} skipped."))
      return

    created = updated = 0
    with transaction.atomic():
      course, _ = Course.objects.get_or_create(name=opts["course"].strip())
      for values in rows:
        skill, _ = Skill.objects.get_or_create(course=course, name=values["skill"])
        qtype = values["type"].lower()
        question = Question.objects.filter(skill=skill, prompt=values["prompt"]).first()
        if question is None:
          question = Question(skill=skill, prompt=values["prompt"])
          created += 1
        else:
          updated += 1
        question.type = qtype
        if question.difficulty is None or question.n_attempts == 0:
          question.difficulty = float(values["difficulty"])
        question.save()

        for model in (MultipleChoiceQuestion, FillQuestion, CodeQuestion):
          if model is not {"mcq": MultipleChoiceQuestion, "fill": FillQuestion,
                           "code": CodeQuestion}[qtype]:
            model.objects.filter(question=question).delete()
        if qtype == "mcq":
          MultipleChoiceQuestion.objects.update_or_create(question=question, defaults={
            "option_a": values["option a"], "option_b": values["option b"],
            "option_c": values["option c"], "option_d": values["option d"],
            "answer": values["answer"].upper()})
        elif qtype == "fill":
          FillQuestion.objects.update_or_create(question=question,
                                                defaults={"answer": values["answer"]})
        else:
          CodeQuestion.objects.update_or_create(question=question,
                                                defaults={"reference_solution": values["answer"]})

    self.stdout.write(self.style.SUCCESS(
      f"Imported into {course.name!r}: {created} new, {updated} updated, {skipped} skipped."))
