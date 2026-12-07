"""Pending information is retained before any data/model execution."""
from copy import deepcopy

class ConversationState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.pending_request = None
        self.last_completed_request = None
        self.last_record = None
        self.last_observation_request = None
        self.last_observation_record = None

    def remember(self, request, record=None):
        if request['intent'] in ('unknown','out_of_scope','control') or (request.get('service_scope') or {}).get('category')=='concept':return
        if request['status']=='clarify':
            self.pending_request=deepcopy(request)
        elif request['status']=='ready':
            self.pending_request=None
            if record is not None:
                self.last_completed_request=deepcopy(request)
                self.last_record=deepcopy(record)
                if request['intent']=='observation':
                    self.last_observation_request=deepcopy(request)
                    self.last_observation_record=deepcopy(record)
        else:
            self.pending_request=None

