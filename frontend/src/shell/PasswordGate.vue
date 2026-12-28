<script setup>
import { useSession } from '../lib/session.js'
import PasswordForm from '../components/PasswordForm.vue'

const { user, load, logout } = useSession()
</script>

<template>
  <div class="center-screen">
    <section class="gate">
      <h1>请先设置新密码</h1>
      <p>账号 {{ user.username }} 还在使用初始密码或临时密码。换成自己的密码后就可以开始使用。</p>
      <PasswordForm @changed="load" />
      <button type="button" class="link-button" @click="logout">换一个账号登录</button>
    </section>
  </div>
</template>
