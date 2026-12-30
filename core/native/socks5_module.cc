// SPDX-License-Identifier: GPL-3.0-only
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <memory>
#include <new>
#include <string_view>

#include "socks5_auth.h"

namespace {
using boringbrowser::Socks5Auth;
constexpr char kAuthName[] = "boringbrowser._socks5.auth";

void Release(PyObject* capsule) {
  delete static_cast<Socks5Auth*>(PyCapsule_GetPointer(capsule, kAuthName));
}

PyObject* Begin(PyObject*, PyObject* args) {
  const char *method, *username, *password;
  Py_ssize_t method_len, username_len, password_len;
  if (!PyArg_ParseTuple(args, "y#y#y#:begin", &method, &method_len, &username,
                        &username_len, &password, &password_len)) {
    return nullptr;
  }
  std::unique_ptr<Socks5Auth> auth(new (std::nothrow) Socks5Auth);
  if (!auth)
    return PyErr_NoMemory();
  const auto result = auth->BuildRequest(
      {method, static_cast<size_t>(method_len)},
      {username, static_cast<size_t>(username_len)},
      {password, static_cast<size_t>(password_len)});
  if (result != Socks5Auth::Result::kOk) {
    PyErr_SetString(PyExc_ConnectionError, "SOCKS5 authentication required");
    return nullptr;
  }
  PyObject* state = PyCapsule_New(auth.get(), kAuthName, Release);
  if (!state)
    return nullptr;
  const auto request = auth.release()->request();
  // Retain state until the response arrives or the coroutine exits.
  PyObject* pair = Py_BuildValue("(Oy#)", state, request.data(),
                                 static_cast<Py_ssize_t>(request.size()));
  Py_DECREF(state);
  return pair;
}

PyObject* Finish(PyObject*, PyObject* args) {
  PyObject* state;
  const char* reply;
  Py_ssize_t length;
  if (!PyArg_ParseTuple(args, "Oy#:finish", &state, &reply, &length))
    return nullptr;
  auto* auth = static_cast<Socks5Auth*>(PyCapsule_GetPointer(state, kAuthName));
  if (!auth)
    return nullptr;
  if (auth->AcceptReply({reply, static_cast<size_t>(length)}) !=
      Socks5Auth::Result::kOk) {
    PyErr_SetString(PyExc_ConnectionError, "SOCKS5 authentication failed");
    return nullptr;
  }
  Py_RETURN_NONE;
}

PyMethodDef kMethods[] = {
    {"begin", Begin, METH_VARARGS, "Validate method, return state and request."},
    {"finish", Finish, METH_VARARGS, "Consume the server authentication reply."},
    {nullptr, nullptr, 0, nullptr},
};

PyModuleDef kModule = {
    PyModuleDef_HEAD_INIT, "_socks5", nullptr, 0, kMethods,
    nullptr, nullptr, nullptr, nullptr,
};
}  // namespace

PyMODINIT_FUNC PyInit__socks5() {
  return PyModule_Create(&kModule);
}
