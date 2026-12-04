"""Platform services for the combined spec (bookings, feedback, barber side, search filters).

Module map (spec B4b):
  db.py        SQLite storage and seed data (barber profiles, posts, sample availability, demo accounts)
  clock.py     Current time in Boston (patched in tests)
  geo.py       Distances
  search.py    M6 Filter service and M7 Ranking service (rule + outcome history, with fallback)
  booking.py   M8 Booking service: slot hold, demo checkout, calendar file, reminders
  feedback.py  M9 Feedback and history: reviews, private notes, attendance, reliability
  barbers.py   M1 Profile service, M2 Instagram import stand-in, M3 Post tagger
  advisor.py   M4 Haircut scan, M10 Next-cut suggester, and the identity / looks guard
  trace.py     R-LOG-01 trace log
"""
