"""Adaptive algorithm

Student skill level estimate: Bayesian belief over levels 1-5 per skill.
Question difficulty estimate: Elo-style difficulty rating.
"""

import math
import random

LEVELS = [1, 2, 3, 4, 5]
SLOPE = 1.7
GUESS = {"mcq": 0.25}             
PRACTICE_DRIFT = 0.02
PRACTICE_TARGET = 0.70
PLACEMENT_TARGET = 0.50
PLACEMENT_CONFIDENCE = 0.80
PLACEMENT_MIN = 10
PLACEMENT_MAX = 30
MASTERY_LEVEL = 4
DEFAULT_DIFFICULTY = 2.5          
MIN_DIFFICULTY, MAX_DIFFICULTY = 0.0, 6.0
RECENT_TO_SKIP = 10


def p_correct(level, difficulty, qtype):
  """Given student at `level`, answers a question of `difficulty` correctly."""
  g = GUESS.get(qtype, 0.0)
  return g + (1 - g) / (1 + math.exp(-SLOPE * (level - difficulty)))

def even_belief():
  """Every level equally likely."""
  return [1 / len(LEVELS)] * len(LEVELS)

def is_valid_belief(belief):
  """True if `belief` is a list of 5 non-negative numbers adding up to 1.
  Useful because UserSkill.belief starts as an empty list."""
  return (
    isinstance(belief, list)
    and len(belief) == len(LEVELS)
    and all(isinstance(p, (int, float)) and p >= 0 for p in belief)
    and abs(sum(belief) - 1) < 1e-6
  )
  
def update_belief(belief, difficulty, qtype, correct, drift=PRACTICE_DRIFT):
  """Bayes' rule, then drift toward an even belief."""
  updated_belief = []
  total = 0
  for p, level in zip(belief, LEVELS):
    pc = p_correct(level, difficulty, qtype)
    weight = p * (pc if correct else 1 - pc)   
    updated_belief.append(weight)
    total += weight                           

  for i in range(len(LEVELS)):
    updated_belief[i] /= total                 
    updated_belief[i] = updated_belief[i] * (1 - drift) + drift / len(LEVELS)
  return updated_belief


def expected_p_correct(belief, difficulty, qtype):
  """Predicted chance of a correct answer (law of total probability)."""
  return sum(p * p_correct(level, difficulty, qtype) for p, level in zip(belief, LEVELS))

def estimate(belief):
  """Best single guess of the level (the average)."""
  return sum(p * level for p, level in zip(belief, LEVELS))


def mastery(belief, level=MASTERY_LEVEL):
  """Probability the student is at `level` or above."""
  return sum(p for p, lv in zip(belief, LEVELS) if lv >= level)


def placement_done(belief, n_answers):
  """Stop at the maximum, or after the minimum once one level is above the confidence bar."""
  if n_answers >= PLACEMENT_MAX:
    return True
  return n_answers >= PLACEMENT_MIN and max(belief) > PLACEMENT_CONFIDENCE


# question difficulty (Elo)
def update_difficulty(difficulty, n_attempts, expected, correct):
  """Right more often than expected -> easier (lower). Wrong -> harder (higher)."""
  k = max(0.05, 0.4 / (1 + n_attempts / 20))           
  new = difficulty - k * (int(correct) - expected)     
  return min(MAX_DIFFICULTY, max(MIN_DIFFICULTY, new))    


# choosing a question
def choose_question(belief, candidates, recent_ids=(), target=PRACTICE_TARGET, top_k=3, rng=random):
  """candidates: list of dicts like {"id": 7, "difficulty": 2.4, "type": "mcq"}.
  Returns one candidate, or None if the list is empty."""
  if not candidates:
    return None
  recent = set(recent_ids)
  pool = [q for q in candidates if q["id"] not in recent] or list(candidates)
  pool.sort(key=lambda q: abs(expected_p_correct(belief, q["difficulty"], q["type"]) - target))
  return rng.choice(pool[:top_k])


if __name__ == "__main__":
  even = even_belief()
  b1 = update_belief(even, 3, "fill", True, drift=0)
  b2 = update_belief(b1, 4, "fill", False, drift=0)
  print("p_correct fill  :", round(p_correct(3, 3, "fill"), 3), "(expect 0.5)")
  print("p_correct mcq   :", round(p_correct(3, 3, "mcq"), 3), "(expect 0.625)")
  print("after right     :", [round(p, 3) for p in b1], "(expect [0.013, 0.062, 0.2, 0.338, 0.387])")
  print("after wrong     :", [round(p, 3) for p in b2], "(expect [0.027, 0.127, 0.359, 0.359, 0.127])")
  print("estimate        :", round(estimate(even), 2), round(estimate(b1), 2), "(expect 3.0 4.02)")
  print("expected P      :", round(expected_p_correct(even, 3, "fill"), 3), "(expect 0.5)")
  print("mastery         :", round(mastery(even), 2), "(expect 0.4)")
  print("elo             :", round(update_difficulty(3.0, 0, 0.537, True), 3), "(expect 2.815)")
  print("placement done? :", placement_done([0, 0, 0.9, 0.1, 0], 10), placement_done(even, 30),
        placement_done([0, 0, 0.9, 0.1, 0], 9), "(expect True True False)")
  qs = [{"id": i, "difficulty": d, "type": "fill"} for i, d in enumerate([0.5, 1.5, 2.5, 4.5])]
  sure_level_2 = [0, 1, 0, 0, 0]
  print("choose          :", choose_question(sure_level_2, qs, top_k=1)["id"], "(expect 1)")
  print("choose empty    :", choose_question(even, []), "(expect None)")