package web

import (
	"crypto/rand"
	"encoding/hex"
	"net/http"
	"sync"
	"time"

	"github.com/gin-gonic/gin"
)

const gateCookie = "__Host-panel-entry"

// 会话只在管理员通过验证后创建，退出或服务重启时失效。
type panelSessions struct {
	mu     sync.Mutex
	expiry map[string]time.Time
}

func (s *panelSessions) login(c *gin.Context, status int, token string, expires time.Time) {
	key := make([]byte, 32)
	if _, err := rand.Read(key); err != nil {
		c.AbortWithStatus(http.StatusInternalServerError)
		return
	}
	id := hex.EncodeToString(key)
	previous, _ := c.Cookie(gateCookie)
	now := time.Now()
	s.mu.Lock()
	for k, deadline := range s.expiry {
		if !now.Before(deadline) {
			delete(s.expiry, k)
		}
	}
	delete(s.expiry, previous)
	s.expiry[id] = expires
	s.mu.Unlock()
	http.SetCookie(c.Writer, &http.Cookie{Name: gateCookie, Value: id, Path: "/", Expires: expires, Secure: true, HttpOnly: true, SameSite: http.SameSiteStrictMode})
	c.JSON(status, gin.H{"code": status, "token": token, "expire": expires.Format(time.RFC3339)})
}

func (s *panelSessions) require(c *gin.Context) {
	id, _ := c.Cookie(gateCookie)
	s.mu.Lock()
	valid := time.Now().Before(s.expiry[id])
	if c.Request.URL.Path == "/auth/logout" {
		delete(s.expiry, id)
		http.SetCookie(c.Writer, &http.Cookie{Name: gateCookie, Path: "/", MaxAge: -1, Secure: true, HttpOnly: true, SameSite: http.SameSiteStrictMode})
	}
	s.mu.Unlock()
	if !valid {
		c.AbortWithStatusJSON(http.StatusUnauthorized, gin.H{"code": 401, "message": "Unauthorized"})
		return
	}
	c.Next()
}
