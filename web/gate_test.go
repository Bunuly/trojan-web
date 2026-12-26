package web

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
)

func TestPanelSessionLifecycle(t *testing.T) {
	sessions := &panelSessions{expiry: make(map[string]time.Time)}
	router := gin.New()
	router.POST("/login", func(c *gin.Context) {
		sessions.login(c, http.StatusOK, "test", time.Now().Add(time.Hour))
	})
	router.Use(sessions.require)
	router.GET("/private", func(c *gin.Context) { c.Status(http.StatusNoContent) })
	router.POST("/auth/logout", func(c *gin.Context) { c.Status(http.StatusOK) })

	request := func(method, path string, cookie *http.Cookie, want int) *httptest.ResponseRecorder {
		t.Helper()
		req := httptest.NewRequest(method, path, nil)
		if cookie != nil {
			req.AddCookie(cookie)
		}
		res := httptest.NewRecorder()
		router.ServeHTTP(res, req)
		if res.Code != want {
			t.Fatalf("%s %s: got %d, want %d", method, path, res.Code, want)
		}
		return res
	}

	request("GET", "/private", nil, 401)
	login := request("POST", "/login", nil, 200)
	cookies := login.Result().Cookies()
	if len(cookies) != 1 {
		t.Fatal("登录后应创建一个入口会话")
	}
	cookie := cookies[0]
	if !cookie.Secure || !cookie.HttpOnly || cookie.SameSite != http.SameSiteStrictMode {
		t.Fatal("入口会话缺少浏览器安全属性")
	}
	request("GET", "/private", cookie, 204)
	request("POST", "/auth/logout", cookie, 200)
	request("GET", "/private", cookie, 401)
}

func TestSubscriptionWithoutPanelSession(t *testing.T) {
	router := gin.New()
	registerPanelRoutes(router, func(c *gin.Context) { c.AbortWithStatus(403) })
	for _, tc := range []struct {
		path string
		code int
		body string
	}{
		{"/trojan/user/subscribe?token=probe", 200, "token is error"},
		{"/trojan/user/subscribe", 200, "token is null"},
		{"/trojan/user", 401, ""},
		{"/trojan/user/page", 401, ""},
	} {
		res := httptest.NewRecorder()
		router.ServeHTTP(res, httptest.NewRequest(http.MethodGet, tc.path, nil))
		if res.Code != tc.code || (tc.body != "" && res.Body.String() != tc.body) {
			t.Errorf("%s: HTTP %d, %q", tc.path, res.Code, res.Body.String())
		}
	}
}
