# StudyPulse Extended Intelligence

This release adds a coherent foundation for the next layer of StudyPulse rather than disconnected UI mockups:

- Goal engine: `/api/intelligence/goals`
- Academic risk engine: `/api/intelligence/risk` and `/api/intelligence/overview`
- Spaced repetition: `/api/intelligence/reviews`
- Smart recovery/rescheduling: `/api/intelligence/recovery`
- Knowledge graph data: `/api/intelligence/knowledge-graph`
- Focus/productivity analytics: `/api/intelligence/focus`
- Tutor / examiner modes: `/api/intelligence/tutor`
- Assignment requirement analysis: `/api/intelligence/assignments/analyze`
- Exam simulation creation: `/api/intelligence/exam-simulations`
- Study groups: `/api/intelligence/groups`
- Academic portfolio: `/api/intelligence/portfolio`
- Institution dashboard: `/api/intelligence/institution/dashboard`
- Security centre: `/api/intelligence/security`
- Data export: `/api/intelligence/export`
- Calendar interoperability: `/api/intelligence/calendar.ics`

The existing PWA service worker and manifest provide the offline/install foundation. Calendar export is standards-based ICS and does not require third-party OAuth credentials. Institution membership is represented by dedicated tenant tables so the commercial multi-institution architecture can be expanded without coupling the core student records to one university.
