obj-m += mbp115_ddi4.o

KDIR ?= /lib/modules/$(shell uname -r)/build
LLVM_FLAG := $(if $(shell grep -q '^CONFIG_CC_IS_CLANG=y' $(KDIR)/.config 2>/dev/null && echo y),LLVM=1,)

all:
	$(MAKE) -C $(KDIR) M=$(CURDIR) $(LLVM_FLAG) modules

clean:
	$(MAKE) -C $(KDIR) M=$(CURDIR) $(LLVM_FLAG) clean
