"""
Analytics & ML predictions.

settings     thresholds and targets (Settings -> Analytics)
data         filters, month helpers and pandas frames loaded from the other modules' tables
people       headcount, joiners, exits, attrition rate
attrition    XGBoost attrition risk with reasons (5.1)
forecast     Holt-Winters headcount and hiring forecast (4.3)
utilization  billable vs bench (4.6, 5.4) and low-utilization alerts
costs        people and payroll cost (5.3, 5.5);  anomalies: Isolation Forest on payroll cost
turnaround   time taken by hiring, onboarding, approvals and grievances against targets (5.2)
registry     model versions: train, save (joblib), load, retrain when old
overview     the dashboard;  export: Excel and PDF

pandas, XGBoost, scikit-learn and statsmodels are imported inside functions, so the app starts fast.
"""
