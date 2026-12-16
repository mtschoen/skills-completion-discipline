"""The only layer that touches platform APIs.

Every other module is testable anywhere because the operating-system probes
live here and take an injectable runner. Slice 2 of issue 145 ships
:mod:`mm.osprobes.posix`; the Windows probes arrive in slice 4.
"""
