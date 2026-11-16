"""rto.py - adaptive retransmission/reassignment timeout (Jacobson/Karels)."""


class RtoEstimator:
    """
        srtt   = 7/8 srtt + 1/8 sample
        rttvar = 3/4 rttvar + 1/4 |srtt - sample|
        RTO    = clamp(srtt + 4*rttvar, floor, ceiling)
    The caller must apply Karn's rule: only feed samples from tasks dispatched once.
    """

    def __init__(self, initial, floor, ceiling):
        self.floor = floor
        self.ceiling = ceiling
        self.srtt = None
        self.rttvar = None
        self.rto = initial

    def sample(self, s):
        if self.srtt is None:
            self.srtt = s
            self.rttvar = s / 2
        else:
            self.rttvar = 0.75 * self.rttvar + 0.25 * abs(self.srtt - s)
            self.srtt = 0.875 * self.srtt + 0.125 * s
        self.rto = min(max(self.srtt + 4 * self.rttvar, self.floor), self.ceiling)

    def timeout_for(self, attempts):
        """Exponential back-off: the n-th dispatch of a task waits RTO * 2^(n-1)."""
        return min(self.rto * (2 ** (min(attempts, 16) - 1)), self.ceiling)
