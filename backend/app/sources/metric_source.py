
from abc import ABC, abstractmethod


class MetricSource(ABC):

    @abstractmethod
    def get_metrics(self):
        pass
