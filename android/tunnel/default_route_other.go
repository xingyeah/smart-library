//go:build !android

package tunnel

// Only Android hides the default route; elsewhere, as in the tests, the node finds it by itself.
func updateDefaultInterface(string) {}
