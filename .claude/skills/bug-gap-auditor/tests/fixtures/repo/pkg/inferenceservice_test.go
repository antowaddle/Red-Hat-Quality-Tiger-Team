package pkg

import "testing"

func TestIsvcStatusReady(t *testing.T) {
	isvc := newInferenceService()
	if isvc.Status.Ready != true {
		t.Errorf("expected ready")
	}
}

func TestIsvcRBACForbidden(t *testing.T) {
	_, err := createIsvcWithShippedRole()
	if !isForbidden(err) {
		t.Fatalf("expected Forbidden from InferenceService create, got %v", err)
	}
}
