# CloudSentinel-AI

AI-powered infrastructure monitoring, anomaly detection, diagnosis, and automated self-healing.

## Overview

CloudSentinel-AI is a Python-based infrastructure monitoring platform. It collects infrastructure metrics, detects abnormal behaviour, generates AI-assisted diagnoses, estimates cost impact, and performs automated recovery.

## Features

1. Infrastructure simulation of five EC2-like instances.
2. CPU, memory, disk, and network monitoring.
3. Rule-based anomaly detection.
4. Statistical anomaly detection using Z-scores.
5. Machine-learning anomaly detection using Isolation Forest.
6. Alert generation, persistence, and resolution.
7. Cost impact analysis and recommendations.
8. Resource forecasting and AI diagnosis using Google Gemini.
9. Automated remediation of simulated infrastructure faults.
10. Local container monitoring and AI-assisted self-healing using Ollama and Podman.

## Technology Stack

- Python, FastAPI and SQLite
- Streamlit and Plotly
- Scikit-learn
- Google Gemini API
- Ollama (Llama 3.2)
- Podman
- AWS CloudWatch integration

## Architecture

Infrastructure Simulator / AWS CloudWatch
        |
        v
Metric Collection -> SQLite
        |
        v
Anomaly Detection -> Alerts
        |
        +-> Cost Analysis
        |
        +-> Forecasting and Gemini Diagnosis
        |
        +-> Simulated Infrastructure Remediation

Local Podman Container
        |
        v
Health Monitoring -> Ollama AI Decision
        |
        v
Automated Recovery -> Health Verification

## Installation

### 1. Clone the repository

Clone your GitHub repository and enter its folder.

### 2. Create a virtual environment

    python -m venv venv
    source venv/bin/activate

### 3. Install dependencies

    pip install -r requirements.txt

### 4. Configure Gemini

Create a `.env` file in the project root:

    GEMINI_API_KEY=your_gemini_api_key

Never commit your API key.

### 5. Configure local AI recovery

Install Podman and Ollama, then download the model:

    ollama pull llama3.2

Ensure the configured Podman container `cs-server-01` is available.

## Running the Application

Start the backend:

    uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000

Start the dashboard in another terminal:

    source venv/bin/activate
    streamlit run dashboard/app.py

Dashboard: http://localhost:8501

API documentation: http://127.0.0.1:8000/docs

## API Endpoints

| Endpoint | Description |
|---|---|
| `/health` | API health |
| `/instances` | List monitored instances |
| `/instances/{instance_id}/metrics` | Instance metrics |
| `/instances/{instance_id}/latest` | Latest reading |
| `/instances/{instance_id}/forecast` | Resource forecast |
| `/instances/{instance_id}/cost` | Cost analysis |
| `/instances/{instance_id}/diagnose` | AI diagnosis |
| `/alerts` | List alerts |
| `/container/status` | Container status |
| `/container/remediations` | Recovery history |

## Testing

Run:

    python -m unittest discover -s tests -v

## Important Limitations

- The default metric source is SIMULATOR, not live AWS infrastructure.
- AWS CloudWatch integration is implemented as an alternative source.
- Phase 9 remediation operates on simulated infrastructure.
- Phase 10 monitors and recovers a local Podman container, not an AWS EC2 instance.
- Gemini diagnosis requires a valid API key and internet access.
- Ollama runs locally.
- Cost estimates are illustrative, not actual AWS billing.

## Project Goal

To demonstrate an integrated infrastructure monitoring and intelligent self-healing workflow using conventional monitoring, machine learning, generative AI, and container automation.
