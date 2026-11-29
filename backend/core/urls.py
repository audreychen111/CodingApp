from django.urls import path

from . import views

urlpatterns = [
  path("auth/register/", views.register),
  path("auth/login/", views.login),
  path("auth/logout/", views.logout),
  path("auth/me/", views.me),
  path("courses/", views.courses),
  path("courses/<int:course_id>/progress/", views.progress),
  path("courses/<int:course_id>/placement/", views.placement),
  path("skills/<int:skill_id>/next/", views.next_question),
  path("answers/", views.submit_answer),
]
