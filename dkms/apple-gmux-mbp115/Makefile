obj-m += apple-gmux.o

KVER ?= $(shell uname -r)
KDIR ?= /lib/modules/$(KVER)/build
LLVM_FLAG := $(if $(shell grep -q '^CONFIG_CC_IS_CLANG=y' $(KDIR)/.config 2>/dev/null && echo y),LLVM=1,)

.PHONY: all clean si_dpm_offsets.h

all: si_dpm_offsets.h
	$(MAKE) -C $(KDIR) M=$(CURDIR) $(LLVM_FLAG) modules

si_dpm_offsets.h: gen-si-dpm-offsets.sh
	sh $(CURDIR)/gen-si-dpm-offsets.sh $(CURDIR)/si_dpm_offsets.h $(KVER)

clean:
	$(MAKE) -C $(KDIR) M=$(CURDIR) $(LLVM_FLAG) clean
	rm -f $(CURDIR)/si_dpm_offsets.h
