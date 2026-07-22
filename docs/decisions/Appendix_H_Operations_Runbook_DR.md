
# H.1 Overview



본 문서는 운영 절차와 장애 대응 표준을 정의한다.

목표

Standard Operation
Incident Response
Recovery
Business Continuity
Disaster Recovery

------------------------------------------------

# H.2 Operational Principles

Monitor

↓

Detect

↓

Respond

↓

Recover

↓

Review

↓

Improve

------------------------------------------------

# H.3 Daily Operations Checklist


매일 확인

Container Status

Workflow Status

Queue Length

Database

Redis

MinIO

API

Storage

Backup

LLM Usage

------------------------------------------------

# H.4 Weekly Checklist



Database Vacuum

Backup Test

Log Rotation

Dependency Update

Security Scan

Performance Review

------------------------------------------------

# H.5 Monthly Checklist



DR Test

Restore Test

Capacity Review

Prompt Review

Model Review

Feature Validation

Knowledge Refresh

------------------------------------------------

# H.6 Incident Classification



Severity

P1

P2

P3

P4

예시

P1

Database Down

Workflow Stop

Event Bus Failure

------------------------------------------------

# H.7 Incident Response


Detect

↓

Classify

↓

Notify

↓

Mitigate

↓

Recover

↓

Root Cause Analysis

↓

Lessons Learned

------------------------------------------------

# H.8 Runbook


Collector Failure

Research Failure

Workflow Failure

Event Failure

Redis Failure

PostgreSQL Failure

MinIO Failure

Dashboard Failure

LLM Failure

Telegram Failure

------------------------------------------------


각 Runbook

Symptoms

Diagnosis

Commands

Recovery

Validation

------------------------------------------------

# H.9 Backup Policy

Database

Daily

Feature Store

Daily

Prompt

Git

Knowledge

Weekly

Report

Weekly

------------------------------------------------

# H.10 Recovery Policy

복구 순서

Infrastructure

↓

Database

↓

Redis

↓

MinIO

↓

Event Bus

↓

Workflow

↓

Research

↓

Dashboard

------------------------------------------------

# H.11 Disaster Recovery


DR 시나리오

Database Loss

Storage Loss

Host Failure

Network Failure

Container Failure

Cloud Failure

------------------------------------------------

# H.12 RTO / RPO

Service	RTO	RPO
PostgreSQL	15 min	5 min
Redis	10 min	5 min
MinIO	30 min	15 min
Workflow	10 min	0 min (Replay)
Dashboard	30 min	N/A

------------------------------------------------

# H.13 Deployment Runbook

Build

↓

Test

↓

Staging

↓

Approval

↓

Production

↓

Validation

------------------------------------------------

# H.14 Rollback Procedure

Deployment

↓

Health Check

↓

Failure

↓

Rollback

↓

Replay

↓

Validation

------------------------------------------------

# H.15 Maintenance Window


절차

공지

↓

Drain

↓

Backup

↓

Upgrade

↓

Validation

↓

Resume

------------------------------------------------

# H.16 Monitoring Runbook

Alert

↓

Dashboard

↓

Logs

↓

Trace

↓

Metrics

↓

Recovery

------------------------------------------------

# H.17 Security Incident

Secret Leak

API Key Leak

Prompt Injection

Unauthorized Access

Malware

Container Escape

------------------------------------------------

# H.18 Business Continuity

Research 지속

Workflow 지속

Data 보존

Event Replay

Fallback LLM

Manual Approval

------------------------------------------------

# H.19 Operations Dashboard

운영 Dashboard

Infrastructure

Workflow

Research

Database

AI Runtime

Cost

Queue

Alert

DR Status

------------------------------------------------

# H.20 Operations Summary

AutoResearch-KR은 표준화된 운영 절차와 재해 복구 체계를 통해 장애 발생 시에도 빠른 복구와 안정적인 서비스 지속을 목표로 한다. 모든 운영 활동은 Runbook을 기반으로 수행되며, 정기적인 백업·복구 테스트와 운영 리뷰를 통해 지속적으로 개선한다.