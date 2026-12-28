<script setup>
import { ROLE_NAMES, useSession } from '../lib/session.js'
import MySessions from '../components/MySessions.vue'
import PasswordForm from '../components/PasswordForm.vue'

const { user, load, logout, signedOut } = useSession()
</script>

<template>
  <div class="wrap account-page">
    <header class="page-head"><h1>我的账号</h1></header>
    <section class="panel"><div class="panel-title"><h2 translate="no">{{ user.username }}</h2><span>{{ ROLE_NAMES[user.role] || user.role }}</span></div><button type="button" class="ghost" @click="logout">退出登录</button></section>
    <section class="panel"><div class="panel-title"><h2>修改密码</h2></div><PasswordForm @changed="load" /></section>
    <MySessions @signed-out="signedOut" />
  </div>
</template>

<style>
.account-page { max-width: 820px; } .account-page .password-form { max-width: 380px; } .account-page .panel + section { margin-top: 16px; }
</style>
