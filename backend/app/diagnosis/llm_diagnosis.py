import ollama


MODEL_NAME = "llama3.2"


def diagnose_alert(
    instance_id,
    metric,
    value,
    severity,
    reason
):
    prompt = f"""
You are a cloud infrastructure monitoring assistant.

Analyze this infrastructure alert.

Instance: {instance_id}
Metric: {metric}
Current value: {value}
Severity: {severity}
Detection reason: {reason}

Provide:
1. Likely cause
2. Infrastructure impact
3. Recommended corrective actions
4. Prevention suggestions

Do not claim certainty when evidence is insufficient.
Do not recommend destructive actions without human approval.

Give a clear and concise technical diagnosis.
"""

    try:
        response = ollama.generate(
            model=MODEL_NAME,
            prompt=prompt
        )

        return {
            "instance_id": instance_id,
            "metric": metric,
            "severity": severity,
            "diagnosis": response["response"],
            "model": MODEL_NAME,
            "status": "success"
        }

    except Exception as error:
        return {
            "instance_id": instance_id,
            "metric": metric,
            "severity": severity,
            "diagnosis": None,
            "status": "error",
            "message": str(error)
        }
