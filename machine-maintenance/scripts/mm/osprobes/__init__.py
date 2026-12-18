"""The only layer that touches platform APIs.

Every other module is testable anywhere because the POSIX and Windows
operating-system probes live here and take injectable runners.
"""
