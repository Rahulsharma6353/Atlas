"""Brand only our private Electron executable with Windows icon/version resources."""
import ctypes
from ctypes import wintypes
import struct

def pad(data): return data+b'\0'*((-len(data))%4)
def block(key,value=b'',children=b'',text=False):
    name=(key+'\0').encode('utf-16le')
    data=pad(b'\0'*6+name)+value
    if children: data=pad(data)+children
    return struct.pack('<HHH',len(data),len(value)//2 if text else len(value),int(text))+data[6:]

def brand(executable,icon):
    api=ctypes.WinDLL('kernel32',use_last_error=True)
    api.BeginUpdateResourceW.argtypes=[wintypes.LPCWSTR,wintypes.BOOL];api.BeginUpdateResourceW.restype=wintypes.HANDLE
    api.UpdateResourceW.argtypes=[wintypes.HANDLE,ctypes.c_void_p,ctypes.c_void_p,wintypes.WORD,ctypes.c_void_p,wintypes.DWORD];api.UpdateResourceW.restype=wintypes.BOOL
    api.EndUpdateResourceW.argtypes=[wintypes.HANDLE,wintypes.BOOL];api.EndUpdateResourceW.restype=wintypes.BOOL
    handle=api.BeginUpdateResourceW(str(executable),False)
    if not handle: raise ctypes.WinError(ctypes.get_last_error())
    def update(kind,ident,data):
        buf=ctypes.create_string_buffer(data)
        if not api.UpdateResourceW(handle,kind,ident,1033,buf,len(data)): raise ctypes.WinError(ctypes.get_last_error())
    try:
        strings={'CompanyName':'Atlas Local','FileDescription':'Atlas Dashboard','FileVersion':'1.0.0','InternalName':'Atlas Dashboard','OriginalFilename':'Atlas Dashboard.exe','ProductName':'Atlas Dashboard','ProductVersion':'1.0.0','LegalCopyright':'Electron contributors; Atlas local shell'}
        children=b''.join(pad(block(k,(v+'\0').encode('utf-16le'),text=True)) for k,v in strings.items())
        table=block('040904B0',children=children,text=True)
        info=block('StringFileInfo',children=table,text=True)
        trans=block('VarFileInfo',children=block('Translation',struct.pack('<HH',1033,1200)))
        fixed=struct.pack('<13I',0xFEEF04BD,0x10000,0x10000,0,0x10000,0,0x3f,0,0x40004,1,0,0,0)
        update(16,1,block('VS_VERSION_INFO',fixed,pad(info)+trans))
        raw=icon.read_bytes();reserved,kind,count=struct.unpack_from('<HHH',raw)
        entries=[]
        for i in range(count):
            width,height,colors,reserved,planes,bits,size,offset=struct.unpack_from('<BBBBHHII',raw,6+i*16)
            update(3,i+1,raw[offset:offset+size])
            entries.append(struct.pack('<BBBBHHIH',width,height,colors,reserved,planes,bits,size,i+1))
        update(14,1,struct.pack('<HHH',0,1,count)+b''.join(entries))
    except BaseException:
        api.EndUpdateResourceW(handle,True)
        raise
    if not api.EndUpdateResourceW(handle,False): raise ctypes.WinError(ctypes.get_last_error())
